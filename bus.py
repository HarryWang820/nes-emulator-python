class Bus:
    def __init__(self):
        self.ram = bytearray(2048)
        self.cart = None
        self.ppu  = None
        self.apu  = None
        self.ctrl = [0, 0]
        self.ctrl_shift = [0, 0]
        self.dma_cycles = 0

    def connect(self, cart, ppu, apu):
        self.cart = cart
        self.ppu  = ppu
        self.apu  = apu
        ppu.cart  = cart
        apu.dmc.bus = self

    def read(self, addr):
        addr &= 0xFFFF
        if addr < 0x2000:
            return self.ram[addr & 0x7FF]
        if addr < 0x4000:
            return self.ppu.read_reg(addr & 7)
        if addr == 0x4015:
            return self.apu.read_status()
        if addr == 0x4016:
            val = (self.ctrl_shift[0] >> 7) & 1
            self.ctrl_shift[0] = (self.ctrl_shift[0] << 1) & 0xFF
            return val
        if addr == 0x4017:
            val = (self.ctrl_shift[1] >> 7) & 1
            self.ctrl_shift[1] = (self.ctrl_shift[1] << 1) & 0xFF
            return val
        if addr >= 0x8000:
            return self.cart.cpu_read(addr)
        return 0

    def write(self, addr, val):
        val  &= 0xFF
        addr &= 0xFFFF
        if addr < 0x2000:
            self.ram[addr & 0x7FF] = val
        elif addr < 0x4000:
            self.ppu.write_reg(addr & 7, val)
        elif addr == 0x4014:
            base = val << 8
            for i in range(256):
                self.ppu.oam[(self.ppu.oam_addr + i) & 0xFF] = self.read(base + i)
            self.dma_cycles = 513
        elif addr == 0x4016:
            self.ctrl_shift[0] = self.ctrl[0]
            self.ctrl_shift[1] = self.ctrl[1]
        elif 0x4000 <= addr <= 0x4013 or addr == 0x4015 or addr == 0x4017:
            self.apu.write(addr, val)
        elif 0x4020 <= addr < 0x8000:
            self.cart.cpu_write(addr, val)
        elif addr >= 0x8000:
            self.cart.cpu_write(addr, val)
