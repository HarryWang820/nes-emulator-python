"""
快速 PPU：按扫描线（而非按周期）渲染，速度提升约 10x。
画面效果接近，Mid-frame scroll 不支持，适合大多数游戏。
"""
from ppu import PALETTE, _REV


class PPUFast:
    def __init__(self):
        self.cart = None
        self.vram = bytearray(2048)
        self.pal  = bytearray(32)
        self.oam  = bytearray(256)
        self.oam_addr = 0

        self.ctrl   = 0
        self.mask   = 0
        self.status = 0
        self.latch  = 0
        self.buf    = 0
        self.v = self.t = self.fx = 0

        # 计时：每3个master tick = 1 CPU tick，341 CPU ticks = 1 scanline
        self.scanline = -1
        self.dot      = 0       # 0..340
        self.frame_complete = False
        self.nmi = False

        self.screen = bytearray(256 * 240)

    # ── PPU memory ────────────────────────────────────────────────────
    def _nt(self, addr):
        addr &= 0x0FFF
        if self.cart.mirror == 0:
            return (addr & 0x03FF) | (0x0400 if addr >= 0x0800 else 0)
        return addr & 0x07FF

    def ppu_read(self, addr):
        addr &= 0x3FFF
        if addr < 0x2000: return self.cart.ppu_read(addr)
        if addr < 0x3F00: return self.vram[self._nt(addr)]
        addr &= 0x1F
        if addr in (0x10,0x14,0x18,0x1C): addr &= 0x0F
        return self.pal[addr]

    def ppu_write(self, addr, val):
        addr &= 0x3FFF
        if addr < 0x2000: self.cart.ppu_write(addr, val); return
        if addr < 0x3F00: self.vram[self._nt(addr)] = val; return
        addr &= 0x1F
        if addr in (0x10,0x14,0x18,0x1C): addr &= 0x0F
        self.pal[addr] = val

    def read_reg(self, reg):
        if reg == 2:
            d = (self.status & 0xE0) | (self.buf & 0x1F)
            self.status &= ~0x80; self.latch = 0; return d
        if reg == 4: return self.oam[self.oam_addr]
        if reg == 7:
            d = self.buf; self.buf = self.ppu_read(self.v)
            if self.v >= 0x3F00: d = self.buf
            self.v = (self.v + (32 if self.ctrl & 4 else 1)) & 0x7FFF
            return d
        return 0

    def write_reg(self, reg, val):
        if reg == 0:
            self.ctrl = val; self.t = (self.t & 0xF3FF) | ((val & 3) << 10)
        elif reg == 1: self.mask = val
        elif reg == 3: self.oam_addr = val
        elif reg == 4: self.oam[self.oam_addr] = val; self.oam_addr = (self.oam_addr+1)&0xFF
        elif reg == 5:
            if self.latch == 0: self.fx = val & 7; self.t = (self.t & 0xFFE0) | (val >> 3); self.latch = 1
            else:
                self.t = (self.t & 0x8FFF) | ((val & 7) << 12)
                self.t = (self.t & 0xFC1F) | ((val >> 3) << 5); self.latch = 0
        elif reg == 6:
            if self.latch == 0: self.t = (self.t & 0x00FF) | ((val & 0x3F) << 8); self.latch = 1
            else: self.t = (self.t & 0xFF00) | val; self.v = self.t; self.latch = 0
        elif reg == 7:
            self.ppu_write(self.v, val)
            self.v = (self.v + (32 if self.ctrl & 4 else 1)) & 0x7FFF

    # ── 渲染一条扫描线 ────────────────────────────────────────────────
    def _render_scanline(self, sl):
        mask = self.mask
        buf  = self.screen
        base = sl * 256
        ppu_read = self.ppu_read

        # 背景
        show_bg  = bool(mask & 0x08)
        show_sp  = bool(mask & 0x10)
        bg_line  = [0] * 256   # (palette_addr) index into 0x3F00+
        bg_opaque = [False] * 256

        if show_bg:
            v = self.v
            fx = self.fx
            nt_x = v & 0x001F
            nt_y = (v & 0x03E0) >> 5
            nt   = (v & 0x0C00) >> 10
            fine_y = (v >> 12) & 7
            pt_base = 0x1000 if (self.ctrl & 0x10) else 0

            px = 0
            while px < 256:
                tile_addr = 0x2000 | (nt << 10) | (nt_y << 5) | nt_x
                tile_id   = ppu_read(tile_addr)
                attr_addr = 0x23C0 | (nt << 10) | ((nt_y >> 2) << 3) | (nt_x >> 2)
                attr      = ppu_read(attr_addr)
                if nt_y & 2: attr >>= 4
                if nt_x & 2: attr >>= 2
                attr &= 3

                lo = ppu_read(pt_base + tile_id * 16 + fine_y)
                hi = ppu_read(pt_base + tile_id * 16 + fine_y + 8)

                for bit in range(7 - fx, -1, -1):
                    if px >= 256: break
                    p = ((lo >> bit) & 1) | (((hi >> bit) & 1) << 1)
                    bg_line[px] = 0x3F00 + attr * 4 + p
                    bg_opaque[px] = p != 0
                    px += 1

                nt_x += 1
                if nt_x == 32:
                    nt_x = 0; nt ^= 1
                fx = 0

        # 精灵
        sp_line = [0] * 256      # palette addr
        sp_pri  = [False] * 256  # True = front
        sp0_pixels = set()

        if show_sp:
            h = 16 if (self.ctrl & 0x20) else 8
            oam = self.oam
            count = 0
            # 从 OAM 末尾往前，让低编号精灵覆盖高编号
            for n in range(63, -1, -1):
                diff = sl - oam[n*4]
                if not (0 <= diff < h): continue
                count += 1
                if count > 8: continue

                attr = oam[n*4+2]
                sx   = oam[n*4+3]
                tid  = oam[n*4+1]
                row  = h - 1 - diff if (attr & 0x80) else diff
                if h == 8:
                    alo = (0x1000 if self.ctrl & 0x08 else 0) + tid * 16 + row
                else:
                    pt = (tid & 1) * 0x1000; tid &= 0xFE
                    if row >= 8: tid += 1; row -= 8
                    alo = pt + tid * 16 + row
                lo = ppu_read(alo)
                hi = ppu_read(alo + 8)
                if attr & 0x40: lo = _REV[lo]; hi = _REV[hi]

                spal = (attr & 3) + 4
                pri  = not bool(attr & 0x20)
                for bit in range(7, -1, -1):
                    spx = sx + (7 - bit)
                    if spx >= 256: continue
                    p = ((lo >> bit) & 1) | (((hi >> bit) & 1) << 1)
                    if p == 0: continue
                    sp_line[spx] = 0x3F00 + spal * 4 + p
                    sp_pri[spx]  = pri
                    if n == 0: sp0_pixels.add(spx)

        # 合并背景和精灵
        pal_read = self.ppu_read
        for x in range(256):
            bg = bg_opaque[x]
            fg = sp_line[x] != 0
            if not bg and not fg:
                buf[base + x] = pal_read(0x3F00) & 0x3F
            elif not bg:
                buf[base + x] = pal_read(sp_line[x]) & 0x3F
            elif not fg:
                buf[base + x] = pal_read(bg_line[x]) & 0x3F
            else:
                if x in sp0_pixels and show_bg and show_sp and x < 255:
                    self.status |= 0x40  # sprite-0 hit
                buf[base + x] = pal_read(sp_line[x] if sp_pri[x] else bg_line[x]) & 0x3F

        # 更新 v 寄存器 scroll（每行末）
        if mask & 0x18:
            # copy x
            self.v = (self.v & ~0x041F) | (self.t & 0x041F)
            # inc y
            v = self.v
            if (v & 0x7000) != 0x7000:
                v += 0x1000
            else:
                v &= ~0x7000
                y = (v & 0x03E0) >> 5
                if y == 29:   y = 0; v ^= 0x0800
                elif y == 31: y = 0
                else:         y += 1
                v = (v & ~0x03E0) | (y << 5)
            self.v = v

    # ── 主时钟（按扫描线步进）────────────────────────────────────────
    def clock(self):
        self.dot += 1
        if self.dot < 341:
            return

        self.dot = 0
        sl = self.scanline

        if sl == -1:
            self.status &= ~0xE0
            if self.mask & 0x18:
                self.v = (self.v & ~0x7BE0) | (self.t & 0x7BE0)
        elif 0 <= sl < 240:
            self._render_scanline(sl)
        elif sl == 241:
            self.status |= 0x80
            if self.ctrl & 0x80:
                self.nmi = True
            self.frame_complete = True

        self.scanline += 1
        if self.scanline >= 261:
            self.scanline = -1
            self.frame_complete = False
