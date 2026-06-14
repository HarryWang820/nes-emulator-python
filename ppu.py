# NES 2C02 PPU

# Standard NES NTSC palette (64 colors)
PALETTE = [
    (84,84,84),(0,30,116),(8,16,144),(48,0,136),(68,0,100),(92,0,48),(84,4,0),(60,24,0),
    (32,42,0),(8,58,0),(0,64,0),(0,60,0),(0,50,60),(0,0,0),(0,0,0),(0,0,0),
    (152,150,152),(8,76,196),(48,50,236),(92,30,228),(136,20,176),(160,20,100),(152,34,32),(120,60,0),
    (84,90,0),(40,114,0),(8,124,0),(0,118,40),(0,102,120),(0,0,0),(0,0,0),(0,0,0),
    (236,238,236),(76,154,236),(120,124,236),(176,98,236),(228,84,236),(236,88,180),(236,106,100),(212,136,32),
    (160,170,0),(116,196,0),(76,208,32),(56,204,108),(56,180,204),(60,60,60),(0,0,0),(0,0,0),
    (236,238,236),(168,204,236),(188,188,236),(212,178,236),(236,174,236),(236,174,212),(236,180,176),(228,196,144),
    (204,210,120),(180,222,120),(168,226,144),(152,226,180),(160,214,228),(160,162,160),(0,0,0),(0,0,0),
]

_REV = [int(f'{i:08b}'[::-1], 2) for i in range(256)]


class PPU:
    def __init__(self):
        self.cart = None
        self.vram = bytearray(2048)   # 2 nametables
        self.pal  = bytearray(32)     # palette RAM
        self.oam  = bytearray(256)    # sprite RAM
        self.oam_addr = 0

        # Registers
        self.ctrl   = 0   # $2000
        self.mask   = 0   # $2001
        self.status = 0   # $2002
        self.latch  = 0   # address write latch
        self.buf    = 0   # data read buffer

        # Internal v/t/x scroll registers
        self.v = 0   # current VRAM address (15 bits)
        self.t = 0   # temporary VRAM address (15 bits)
        self.fx = 0  # fine X (3 bits)

        # Timing
        self.scanline = -1
        self.cycle    = 0
        self.frame_complete = False
        self.nmi = False

        # Background shift registers
        self.bg_tile_id   = 0
        self.bg_tile_attr = 0
        self.bg_tile_lo   = 0
        self.bg_tile_hi   = 0
        self.bg_shift_pat_lo  = 0
        self.bg_shift_pat_hi  = 0
        self.bg_shift_attr_lo = 0
        self.bg_shift_attr_hi = 0

        # Sprite data for current scanline
        self.sp_count  = 0
        self.sp_lo     = [0]*8
        self.sp_hi     = [0]*8
        self.sp_attr   = [0]*8
        self.sp_x      = [0]*8
        self.sp0_hit_possible = False

        # Screen pixel buffer (indices into PALETTE)
        self.screen = bytearray(256 * 240)

    # ── PPU memory ────────────────────────────────────────────────────
    def _nt_addr(self, addr):
        addr &= 0x0FFF
        if self.cart.mirror == 0:  # horizontal
            return (addr & 0x03FF) | (0x0400 if addr >= 0x0800 else 0)
        else:                       # vertical
            return addr & 0x07FF

    def ppu_read(self, addr):
        addr &= 0x3FFF
        if addr < 0x2000: return self.cart.ppu_read(addr)
        if addr < 0x3F00: return self.vram[self._nt_addr(addr)]
        addr &= 0x1F
        if addr in (0x10,0x14,0x18,0x1C): addr &= 0x0F
        return self.pal[addr]

    def ppu_write(self, addr, val):
        addr &= 0x3FFF
        if addr < 0x2000: self.cart.ppu_write(addr, val); return
        if addr < 0x3F00: self.vram[self._nt_addr(addr)] = val; return
        addr &= 0x1F
        if addr in (0x10,0x14,0x18,0x1C): addr &= 0x0F
        self.pal[addr] = val

    # ── CPU-facing register access ────────────────────────────────────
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
            self.ctrl = val
            self.t = (self.t & 0xF3FF) | ((val & 3) << 10)
        elif reg == 1: self.mask = val
        elif reg == 3: self.oam_addr = val
        elif reg == 4: self.oam[self.oam_addr] = val; self.oam_addr = (self.oam_addr+1)&0xFF
        elif reg == 5:
            if self.latch == 0:
                self.fx = val & 7; self.t = (self.t & 0xFFE0) | (val >> 3); self.latch = 1
            else:
                self.t = (self.t & 0x8FFF) | ((val & 7) << 12)
                self.t = (self.t & 0xFC1F) | ((val >> 3) << 5); self.latch = 0
        elif reg == 6:
            if self.latch == 0:
                self.t = (self.t & 0x00FF) | ((val & 0x3F) << 8); self.latch = 1
            else:
                self.t = (self.t & 0xFF00) | val; self.v = self.t; self.latch = 0
        elif reg == 7:
            self.ppu_write(self.v, val)
            self.v = (self.v + (32 if self.ctrl & 4 else 1)) & 0x7FFF

    # ── Main clock (all helpers inlined for speed) ────────────────────
    def clock(self):
        sl = self.scanline
        cy = self.cycle
        mask = self.mask
        render = mask & 0x18

        if -1 <= sl < 240:
            if sl == -1 and cy == 1:
                self.status &= ~0xE0

            if (2 <= cy < 258) or (321 <= cy < 338):
                # update bg shifters
                if mask & 0x08:
                    self.bg_shift_pat_lo  = (self.bg_shift_pat_lo  << 1) & 0xFFFF
                    self.bg_shift_pat_hi  = (self.bg_shift_pat_hi  << 1) & 0xFFFF
                    self.bg_shift_attr_lo = (self.bg_shift_attr_lo << 1) & 0xFFFF
                    self.bg_shift_attr_hi = (self.bg_shift_attr_hi << 1) & 0xFFFF
                # update sprite x counters
                if mask & 0x10:
                    sp_x = self.sp_x; sp_lo = self.sp_lo; sp_hi = self.sp_hi
                    for i in range(self.sp_count):
                        if sp_x[i] > 0: sp_x[i] -= 1
                        else:
                            sp_lo[i] = (sp_lo[i] << 1) & 0xFF
                            sp_hi[i] = (sp_hi[i] << 1) & 0xFF

                phase = (cy - 1) & 7
                if phase == 0:
                    # load shifters
                    self.bg_shift_pat_lo  = (self.bg_shift_pat_lo  & 0xFF00) | self.bg_tile_lo
                    self.bg_shift_pat_hi  = (self.bg_shift_pat_hi  & 0xFF00) | self.bg_tile_hi
                    self.bg_shift_attr_lo = (self.bg_shift_attr_lo & 0xFF00) | (0xFF if self.bg_tile_attr & 1 else 0)
                    self.bg_shift_attr_hi = (self.bg_shift_attr_hi & 0xFF00) | (0xFF if self.bg_tile_attr & 2 else 0)
                    self.bg_tile_id = self.ppu_read(0x2000 | (self.v & 0x0FFF))
                elif phase == 2:
                    a = self.ppu_read(0x23C0 | (self.v & 0x0C00) | ((self.v >> 4) & 0x38) | ((self.v >> 2) & 7))
                    if self.v & 0x40: a >>= 4
                    if self.v & 0x02: a >>= 2
                    self.bg_tile_attr = a & 3
                elif phase == 4:
                    pt = 0x1000 if (self.ctrl & 0x10) else 0
                    self.bg_tile_lo = self.ppu_read(pt + self.bg_tile_id * 16 + ((self.v >> 12) & 7))
                elif phase == 6:
                    pt = 0x1000 if (self.ctrl & 0x10) else 0
                    self.bg_tile_hi = self.ppu_read(pt + self.bg_tile_id * 16 + ((self.v >> 12) & 7) + 8)
                elif phase == 7 and render:
                    # inc_x
                    if (self.v & 0x001F) == 31:
                        self.v &= ~0x001F; self.v ^= 0x0400
                    else:
                        self.v += 1

            if cy == 256 and render:
                # inc_y
                if (self.v & 0x7000) != 0x7000:
                    self.v += 0x1000
                else:
                    self.v &= ~0x7000
                    y = (self.v & 0x03E0) >> 5
                    if y == 29:   y = 0; self.v ^= 0x0800
                    elif y == 31: y = 0
                    else:         y += 1
                    self.v = (self.v & ~0x03E0) | (y << 5)

            if cy == 257:
                # load shifters
                self.bg_shift_pat_lo  = (self.bg_shift_pat_lo  & 0xFF00) | self.bg_tile_lo
                self.bg_shift_pat_hi  = (self.bg_shift_pat_hi  & 0xFF00) | self.bg_tile_hi
                self.bg_shift_attr_lo = (self.bg_shift_attr_lo & 0xFF00) | (0xFF if self.bg_tile_attr & 1 else 0)
                self.bg_shift_attr_hi = (self.bg_shift_attr_hi & 0xFF00) | (0xFF if self.bg_tile_attr & 2 else 0)
                if render:  # copy_x
                    self.v = (self.v & ~0x041F) | (self.t & 0x041F)

            if cy == 338 or cy == 340:
                self.bg_tile_id = self.ppu_read(0x2000 | (self.v & 0x0FFF))

            if sl == -1 and 280 <= cy < 305 and render:
                self.v = (self.v & ~0x7BE0) | (self.t & 0x7BE0)

            # sprite evaluation
            if cy == 257 and sl >= 0:
                self.sp_count = 0
                self.sp0_hit_possible = False
                h = 16 if (self.ctrl & 0x20) else 8
                oam = self.oam
                for n in range(64):
                    diff = sl - oam[n * 4]
                    if 0 <= diff < h:
                        sc = self.sp_count
                        if sc < 8:
                            if n == 0: self.sp0_hit_possible = True
                            attr = oam[n*4+2]
                            self.sp_attr[sc] = attr
                            self.sp_x[sc]    = oam[n*4+3]
                            tid = oam[n*4+1]
                            row = h - 1 - diff if (attr & 0x80) else diff
                            if h == 8:
                                alo = (0x1000 if self.ctrl & 0x08 else 0) + tid * 16 + row
                            else:
                                pt = (tid & 1) * 0x1000; tid &= 0xFE
                                if row >= 8: tid += 1; row -= 8
                                alo = pt + tid * 16 + row
                            lo = self.ppu_read(alo)
                            hi = self.ppu_read(alo + 8)
                            if attr & 0x40:
                                lo = _REV[lo]; hi = _REV[hi]
                            self.sp_lo[sc] = lo
                            self.sp_hi[sc] = hi
                        self.sp_count += 1
                if self.sp_count > 8:
                    self.status |= 0x20; self.sp_count = 8

        # pixel output
        if 0 <= sl < 240 and 1 <= cy <= 256:
            bg_px = bg_pal = 0
            if mask & 0x08:
                mux = 0x8000 >> self.fx
                bg_px  = (2 if self.bg_shift_pat_hi  & mux else 0) | (1 if self.bg_shift_pat_lo  & mux else 0)
                bg_pal = (2 if self.bg_shift_attr_hi & mux else 0) | (1 if self.bg_shift_attr_lo & mux else 0)

            fg_px = fg_pal = fg_pri = 0
            sp0_rendered = False
            if mask & 0x10:
                sp_x = self.sp_x; sp_lo = self.sp_lo; sp_hi = self.sp_hi
                for i in range(self.sp_count):
                    if sp_x[i] == 0:
                        fp = (2 if sp_hi[i] & 0x80 else 0) | (1 if sp_lo[i] & 0x80 else 0)
                        if fp:
                            fg_px  = fp
                            fg_pal = (self.sp_attr[i] & 3) + 4
                            fg_pri = 0 if (self.sp_attr[i] & 0x20) else 1
                            if i == 0: sp0_rendered = True
                            break

            px = pal = 0
            if bg_px == 0 and fg_px == 0: px = 0; pal = 0
            elif bg_px == 0:              px = fg_px; pal = fg_pal
            elif fg_px == 0:              px = bg_px; pal = bg_pal
            else:
                if fg_pri: px = fg_px; pal = fg_pal
                else:       px = bg_px; pal = bg_pal
                if sp0_rendered and self.sp0_hit_possible:
                    if (self.mask & 0x08) and (self.mask & 0x10):
                        self.status |= 0x40

            color_idx = self.ppu_read(0x3F00 + pal * 4 + px) & 0x3F
            self.screen[sl * 256 + (cy - 1)] = color_idx

        # ── VBLANK ────────────────────────────────────────────────────
        if sl == 241 and cy == 1:
            self.status |= 0x80
            if self.ctrl & 0x80: self.nmi = True
            self.frame_complete = True

        self.cycle += 1
        if self.cycle >= 341:
            self.cycle = 0
            self.scanline += 1
            if self.scanline >= 261:
                self.scanline = -1
                self.frame_complete = False
