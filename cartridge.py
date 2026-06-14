class Cartridge:
    def __init__(self, path):
        with open(path, 'rb') as f:
            data = bytearray(f.read())
        assert data[:4] == bytearray(b'NES\x1a'), "Not a valid NES ROM"
        prg_count = data[4]
        chr_count = data[5]
        self.mapper_id = (data[7] & 0xF0) | (data[6] >> 4)
        self.mirror = data[6] & 1  # 0=horizontal, 1=vertical
        trainer = bool(data[6] & 0x04)
        offset = 16 + (512 if trainer else 0)
        prg_size = prg_count * 16384
        chr_size = chr_count * 8192
        self.prg = data[offset:offset + prg_size]
        chr_data = data[offset + prg_size:offset + prg_size + chr_size]
        self.chr = bytearray(chr_data) if chr_size else bytearray(8192)
        self.prg_count = prg_count
        self.chr_count = chr_count

        # Mapper state
        # Mapper 0 (NROM)
        self.prg_mask = len(self.prg) - 1
        # Mapper 1 (MMC1)
        self.m1_shift = 0x10
        self.m1_ctrl  = 0x0C
        self.m1_prg_bank = 0
        self.m1_chr_bank0 = 0
        self.m1_chr_bank1 = 0
        # Mapper 2 (UxROM)
        self.m2_bank = 0
        # Mapper 3 (CNROM)
        self.m3_chr_bank = 0
        # Mapper 4 (MMC3)
        self.m4_reg = [0]*8
        self.m4_target = 0
        self.m4_prg_mode = 0
        self.m4_chr_mode = 0
        self.m4_prg_banks = [0, 1, prg_count*2-2, prg_count*2-1]
        self.m4_chr_banks = [0]*8
        self.m4_irq_latch = 0
        self.m4_irq_counter = 0
        self.m4_irq_enable = False
        self.irq_pending = False
        # Mapper 7 (AxROM)
        self.m7_bank = 0
        # Mapper 66 (GxROM)
        self.m66_prg = 0
        self.m66_chr = 0
        # Mapper 240 (海盗 Mapper, 用于荆轲新传)
        self.m240_prg = 0
        self.m240_chr = 0

    # ── CPU read/write ────────────────────────────────────────────────
    def cpu_read(self, addr):
        mid = self.mapper_id
        if mid == 0:
            return self.prg[(addr - 0x8000) & self.prg_mask]

        elif mid == 1:  # MMC1
            if addr < 0xC000:
                ctrl_prg = (self.m1_ctrl >> 2) & 3
                if ctrl_prg in (0, 1):
                    bank = (self.m1_prg_bank & 0xFE) * 0x4000
                    return self.prg[(bank + (addr - 0x8000)) % len(self.prg)]
                elif ctrl_prg == 2:
                    return self.prg[(addr - 0x8000) % len(self.prg)]
                else:
                    bank = self.m1_prg_bank * 0x4000
                    return self.prg[(bank + (addr - 0x8000)) % len(self.prg)]
            else:
                ctrl_prg = (self.m1_ctrl >> 2) & 3
                if ctrl_prg in (0, 1):
                    bank = (self.m1_prg_bank | 1) * 0x4000
                    return self.prg[(bank + (addr - 0xC000)) % len(self.prg)]
                elif ctrl_prg == 2:
                    bank = self.m1_prg_bank * 0x4000
                    return self.prg[(bank + (addr - 0xC000)) % len(self.prg)]
                else:
                    return self.prg[((self.prg_count - 1) * 0x4000 + (addr - 0xC000)) % len(self.prg)]

        elif mid == 2:  # UxROM
            if addr < 0xC000:
                return self.prg[(self.m2_bank * 0x4000 + (addr - 0x8000)) % len(self.prg)]
            return self.prg[((self.prg_count - 1) * 0x4000 + (addr - 0xC000)) % len(self.prg)]

        elif mid == 3:  # CNROM
            return self.prg[(addr - 0x8000) & self.prg_mask]

        elif mid == 4:  # MMC3
            b = self.m4_prg_banks
            if   addr < 0xA000: return self.prg[(b[0] * 0x2000 + (addr - 0x8000)) % len(self.prg)]
            elif addr < 0xC000: return self.prg[(b[1] * 0x2000 + (addr - 0xA000)) % len(self.prg)]
            elif addr < 0xE000: return self.prg[(b[2] * 0x2000 + (addr - 0xC000)) % len(self.prg)]
            else:               return self.prg[(b[3] * 0x2000 + (addr - 0xE000)) % len(self.prg)]

        elif mid == 7:  # AxROM
            return self.prg[(self.m7_bank * 0x8000 + (addr - 0x8000)) % len(self.prg)]

        elif mid == 66:  # GxROM
            return self.prg[(self.m66_prg * 0x8000 + (addr - 0x8000)) % len(self.prg)]

        elif mid == 240:  # 荆轲新传
            base = self.m240_prg * 0x8000
            return self.prg[(base + (addr - 0x8000)) % len(self.prg)]

        return self.prg[(addr - 0x8000) & self.prg_mask]

    def cpu_write(self, addr, val):
        mid = self.mapper_id
        if mid == 1:  # MMC1 serial shift
            if val & 0x80:
                self.m1_shift = 0x10; self.m1_ctrl |= 0x0C
            else:
                full = (val & 1) << 4 | self.m1_shift >> 1
                if self.m1_shift & 1:
                    if   addr < 0xA000: self.m1_ctrl      = full
                    elif addr < 0xC000: self.m1_chr_bank0 = full
                    elif addr < 0xE000: self.m1_chr_bank1 = full
                    else:               self.m1_prg_bank   = full & 0x0F
                    self.m1_shift = 0x10
                else:
                    self.m1_shift = full

        elif mid == 2:
            self.m2_bank = val & (self.prg_count - 1)

        elif mid == 3:
            self.m3_chr_bank = val & (self.chr_count - 1) if self.chr_count else 0

        elif mid == 4:  # MMC3
            if addr < 0xA000:
                if addr & 1:
                    t = self.m4_target
                    self.m4_reg[t] = val
                    nb = self.prg_count * 2
                    if t == 6: self.m4_prg_banks[0 if not self.m4_prg_mode else 2] = val & (nb-1)
                    elif t == 7: self.m4_prg_banks[1] = val & (nb-1)
                else:
                    self.m4_target   = val & 7
                    self.m4_prg_mode = (val >> 6) & 1
                    self.m4_chr_mode = (val >> 7) & 1
                    nb = self.prg_count * 2
                    if self.m4_prg_mode:
                        self.m4_prg_banks[2] = nb - 2
                        self.m4_prg_banks[0] = self.m4_reg[6] & (nb-1)
                    else:
                        self.m4_prg_banks[0] = self.m4_reg[6] & (nb-1)
                        self.m4_prg_banks[2] = nb - 2
            elif addr < 0xC000:
                pass  # mirroring / PRG RAM protect (ignore)
            elif addr < 0xE000:
                if addr & 1: self.m4_irq_counter = 0
                else:        self.m4_irq_latch = val
            else:
                self.m4_irq_enable = bool(addr & 1)
                if not self.m4_irq_enable: self.irq_pending = False

        elif mid == 7:
            self.m7_bank = val & 7
            self.mirror  = 0 if (val & 0x10) else 1

        elif mid == 66:
            self.m66_chr = val & 3
            self.m66_prg = (val >> 4) & 3

        elif mid == 240:
            # 写入 $4020-$5FFF 区域设置 bank
            self.m240_chr = val & 0x0F
            self.m240_prg = (val >> 4) & 0x0F

    # ── PPU read/write ────────────────────────────────────────────────
    def ppu_read(self, addr):
        addr &= 0x1FFF
        mid = self.mapper_id
        if mid in (0, 2, 7):
            return self.chr[addr]
        elif mid == 1:
            if self.m1_ctrl & 0x10:
                bank = self.m1_chr_bank0 if addr < 0x1000 else self.m1_chr_bank1
                return self.chr[(bank * 0x1000 + (addr & 0x0FFF)) % len(self.chr)]
            else:
                bank = self.m1_chr_bank0 & 0xFE
                return self.chr[(bank * 0x1000 + addr) % len(self.chr)]
        elif mid == 3:
            return self.chr[(self.m3_chr_bank * 0x2000 + addr) % len(self.chr)]
        elif mid == 4:
            cb = self.m4_reg
            if self.m4_chr_mode == 0:
                banks = [(cb[0]&0xFE)*0x400, (cb[0]|1)*0x400,
                         (cb[1]&0xFE)*0x400, (cb[1]|1)*0x400,
                         cb[2]*0x400, cb[3]*0x400, cb[4]*0x400, cb[5]*0x400]
            else:
                banks = [cb[2]*0x400, cb[3]*0x400, cb[4]*0x400, cb[5]*0x400,
                         (cb[0]&0xFE)*0x400, (cb[0]|1)*0x400,
                         (cb[1]&0xFE)*0x400, (cb[1]|1)*0x400]
            slot = addr // 0x400
            return self.chr[(banks[slot] + addr % 0x400) % len(self.chr)]
        elif mid == 66:
            return self.chr[(self.m66_chr * 0x2000 + addr) % len(self.chr)]
        elif mid == 240:
            return self.chr[(self.m240_chr * 0x2000 + addr) % len(self.chr)]
        return self.chr[addr % len(self.chr)]

    def ppu_write(self, addr, val):
        if not self.chr_count:  # CHR-RAM
            self.chr[addr & 0x1FFF] = val
