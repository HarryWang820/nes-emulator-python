# MOS 6502 CPU

class CPU:
    C, Z, I, D, B, U, V, N = 0, 1, 2, 3, 4, 5, 6, 7

    def __init__(self, bus):
        self.bus = bus
        self.a = self.x = self.y = 0
        self.sp = 0xFD
        self.pc = 0
        self.p = 0x24  # I and U set
        self.cycles = 0
        self._mode = ''
        self._build_table()

    def flag(self, f): return (self.p >> f) & 1
    def set_flag(self, f, v):
        if v: self.p |= (1 << f)
        else: self.p &= ~(1 << f) & 0xFF

    def read(self, addr): return self.bus.read(addr & 0xFFFF)
    def write(self, addr, val): self.bus.write(addr & 0xFFFF, val & 0xFF)
    def read16(self, addr): return self.read(addr) | (self.read((addr+1)&0xFFFF) << 8)

    def push(self, val):
        self.write(0x100 + self.sp, val)
        self.sp = (self.sp - 1) & 0xFF

    def pop(self):
        self.sp = (self.sp + 1) & 0xFF
        return self.read(0x100 + self.sp)

    def reset(self):
        self.a = self.x = self.y = 0
        self.sp = 0xFD
        self.p = 0x24
        self.pc = self.read16(0xFFFC)
        self.cycles = 8

    def nmi(self):
        self.push((self.pc >> 8) & 0xFF)
        self.push(self.pc & 0xFF)
        self.set_flag(self.B, 0)
        self.set_flag(self.U, 1)
        self.set_flag(self.I, 1)
        self.push(self.p)
        self.pc = self.read16(0xFFFA)
        self.cycles = 8

    def irq(self):
        if not self.flag(self.I):
            self.push((self.pc >> 8) & 0xFF)
            self.push(self.pc & 0xFF)
            self.set_flag(self.B, 0)
            self.set_flag(self.U, 1)
            self.set_flag(self.I, 1)
            self.push(self.p)
            self.pc = self.read16(0xFFFE)
            self.cycles = 7

    def step(self):
        if self.cycles > 0:
            self.cycles -= 1
            return
        opcode = self.read(self.pc)
        self.pc = (self.pc + 1) & 0xFFFF
        self.set_flag(self.U, 1)
        instr = self.table[opcode]
        if instr:
            operate, mode_name, addrmode, base = instr
            self.cycles = base
            self._mode = mode_name
            addr, page = addrmode()
            if operate(addr) and page:
                self.cycles += 1
        else:
            self.cycles = 2
        self.set_flag(self.U, 1)
        self.cycles -= 1

    def _zn(self, v):
        self.set_flag(self.Z, v == 0)
        self.set_flag(self.N, v & 0x80)

    # ── Addressing modes ──────────────────────────────────────────────
    def IMP(self): return 0, False
    def ACC(self): return 0, False

    def IMM(self):
        a = self.pc; self.pc = (self.pc+1)&0xFFFF; return a, False

    def ZP0(self):
        a = self.read(self.pc); self.pc = (self.pc+1)&0xFFFF; return a, False

    def ZPX(self):
        a = (self.read(self.pc)+self.x)&0xFF; self.pc=(self.pc+1)&0xFFFF; return a, False

    def ZPY(self):
        a = (self.read(self.pc)+self.y)&0xFF; self.pc=(self.pc+1)&0xFFFF; return a, False

    def REL(self):
        off = self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        if off & 0x80: off -= 256
        return (self.pc+off)&0xFFFF, False

    def ABS(self):
        lo=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        hi=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        return (hi<<8)|lo, False

    def ABX(self):
        lo=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        hi=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        base=(hi<<8)|lo; addr=(base+self.x)&0xFFFF
        return addr, (addr&0xFF00)!=(base&0xFF00)

    def ABY(self):
        lo=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        hi=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        base=(hi<<8)|lo; addr=(base+self.y)&0xFFFF
        return addr, (addr&0xFF00)!=(base&0xFF00)

    def IND(self):
        lo=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        hi=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        ptr=(hi<<8)|lo
        # 6502 page-boundary bug
        if lo==0xFF:
            addr=(self.read(ptr&0xFF00)<<8)|self.read(ptr)
        else:
            addr=(self.read(ptr+1)<<8)|self.read(ptr)
        return addr, False

    def IZX(self):
        t=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        ptr=(t+self.x)&0xFF
        return (self.read((ptr+1)&0xFF)<<8)|self.read(ptr), False

    def IZY(self):
        t=self.read(self.pc); self.pc=(self.pc+1)&0xFFFF
        base=(self.read((t+1)&0xFF)<<8)|self.read(t)
        addr=(base+self.y)&0xFFFF
        return addr, (addr&0xFF00)!=(base&0xFF00)

    # ── Instructions ──────────────────────────────────────────────────
    def ADC(self, a):
        f = self.read(a)
        t = self.a + f + self.flag(self.C)
        self.set_flag(self.C, t > 0xFF)
        self.set_flag(self.V, (~(self.a^f)&(self.a^t))&0x80)
        self.a = t & 0xFF; self._zn(self.a); return True

    def AND(self, a): self.a &= self.read(a); self._zn(self.a); return True

    def ASL(self, a):
        if self._mode == 'ACC':
            self.set_flag(self.C, self.a & 0x80)
            self.a = (self.a<<1)&0xFF; self._zn(self.a)
        else:
            v = self.read(a); self.set_flag(self.C, v&0x80)
            v = (v<<1)&0xFF; self.write(a,v); self._zn(v)
        return False

    def _branch(self, a, cond):
        if cond:
            self.cycles += 1
            if (a&0xFF00)!=(self.pc&0xFF00): self.cycles += 1
            self.pc = a
        return False

    def BCC(self, a): return self._branch(a, not self.flag(self.C))
    def BCS(self, a): return self._branch(a, self.flag(self.C))
    def BEQ(self, a): return self._branch(a, self.flag(self.Z))
    def BMI(self, a): return self._branch(a, self.flag(self.N))
    def BNE(self, a): return self._branch(a, not self.flag(self.Z))
    def BPL(self, a): return self._branch(a, not self.flag(self.N))
    def BVC(self, a): return self._branch(a, not self.flag(self.V))
    def BVS(self, a): return self._branch(a, self.flag(self.V))

    def BIT(self, a):
        v = self.read(a)
        self.set_flag(self.Z, (self.a&v)==0)
        self.set_flag(self.N, v&0x80); self.set_flag(self.V, v&0x40)
        return False

    def BRK(self, a):
        self.pc = (self.pc+1)&0xFFFF
        self.set_flag(self.I,1); self.push((self.pc>>8)&0xFF); self.push(self.pc&0xFF)
        self.set_flag(self.B,1); self.push(self.p); self.set_flag(self.B,0)
        self.pc = self.read16(0xFFFE); return False

    def CLC(self, a): self.set_flag(self.C, 0); return False
    def CLD(self, a): self.set_flag(self.D, 0); return False
    def CLI(self, a): self.set_flag(self.I, 0); return False
    def CLV(self, a): self.set_flag(self.V, 0); return False

    def _cmp(self, reg, a):
        v = self.read(a); t = reg - v
        self.set_flag(self.C, reg >= v); self._zn(t & 0xFF); return True

    def CMP(self, a): return self._cmp(self.a, a)
    def CPX(self, a): return self._cmp(self.x, a)
    def CPY(self, a): return self._cmp(self.y, a)

    def DEC(self, a):
        v = (self.read(a)-1)&0xFF; self.write(a,v); self._zn(v); return False

    def DEX(self, a): self.x=(self.x-1)&0xFF; self._zn(self.x); return False
    def DEY(self, a): self.y=(self.y-1)&0xFF; self._zn(self.y); return False

    def EOR(self, a): self.a ^= self.read(a); self._zn(self.a); return True

    def INC(self, a):
        v = (self.read(a)+1)&0xFF; self.write(a,v); self._zn(v); return False

    def INX(self, a): self.x=(self.x+1)&0xFF; self._zn(self.x); return False
    def INY(self, a): self.y=(self.y+1)&0xFF; self._zn(self.y); return False
    def JMP(self, a): self.pc = a; return False

    def JSR(self, a):
        ret = (self.pc-1)&0xFFFF
        self.push((ret>>8)&0xFF); self.push(ret&0xFF)
        self.pc = a; return False

    def LDA(self, a): self.a=self.read(a); self._zn(self.a); return True
    def LDX(self, a): self.x=self.read(a); self._zn(self.x); return True
    def LDY(self, a): self.y=self.read(a); self._zn(self.y); return True

    def LSR(self, a):
        if self._mode == 'ACC':
            self.set_flag(self.C, self.a&1); self.a>>=1; self._zn(self.a)
        else:
            v=self.read(a); self.set_flag(self.C,v&1); v>>=1
            self.write(a,v); self._zn(v)
        return False

    def NOP(self, a): return False
    def ORA(self, a): self.a |= self.read(a); self._zn(self.a); return True
    def PHA(self, a): self.push(self.a); return False
    def PHP(self, a): self.push(self.p|(1<<self.B)|(1<<self.U)); return False

    def PLA(self, a): self.a=self.pop(); self._zn(self.a); return False
    def PLP(self, a): self.p=self.pop(); self.set_flag(self.U,1); return False

    def ROL(self, a):
        c = self.flag(self.C)
        if self._mode == 'ACC':
            self.set_flag(self.C, self.a&0x80)
            self.a=((self.a<<1)|c)&0xFF; self._zn(self.a)
        else:
            v=self.read(a); self.set_flag(self.C, v&0x80)
            v=((v<<1)|c)&0xFF; self.write(a,v); self._zn(v)
        return False

    def ROR(self, a):
        c = self.flag(self.C)
        if self._mode == 'ACC':
            self.set_flag(self.C, self.a&1)
            self.a=((c<<7)|(self.a>>1))&0xFF; self._zn(self.a)
        else:
            v=self.read(a); self.set_flag(self.C, v&1)
            v=((c<<7)|(v>>1))&0xFF; self.write(a,v); self._zn(v)
        return False

    def RTI(self, a):
        self.p=self.pop(); self.set_flag(self.U,1)
        lo=self.pop(); hi=self.pop(); self.pc=(hi<<8)|lo; return False

    def RTS(self, a):
        lo=self.pop(); hi=self.pop(); self.pc=((hi<<8)|lo+1)&0xFFFF; return False

    def SBC(self, a):
        f = self.read(a) ^ 0xFF
        t = self.a + f + self.flag(self.C)
        self.set_flag(self.C, t>0xFF)
        self.set_flag(self.V, (~(self.a^f)&(self.a^t))&0x80)
        self.a=t&0xFF; self._zn(self.a); return True

    def SEC(self, a): self.set_flag(self.C,1); return False
    def SED(self, a): self.set_flag(self.D,1); return False
    def SEI(self, a): self.set_flag(self.I,1); return False

    def STA(self, a): self.write(a, self.a); return False
    def STX(self, a): self.write(a, self.x); return False
    def STY(self, a): self.write(a, self.y); return False

    def TAX(self, a): self.x=self.a; self._zn(self.x); return False
    def TAY(self, a): self.y=self.a; self._zn(self.y); return False
    def TSX(self, a): self.x=self.sp; self._zn(self.x); return False
    def TXA(self, a): self.a=self.x; self._zn(self.a); return False
    def TXS(self, a): self.sp=self.x; return False
    def TYA(self, a): self.a=self.y; self._zn(self.a); return False
    def XXX(self, a): return False

    def _build_table(self):
        _ = None
        # (operate, mode_name, addrmode_fn, cycles)
        raw = {
            0x00:(self.BRK,'IMP',self.IMP,7), 0x01:(self.ORA,'IZX',self.IZX,6),
            0x05:(self.ORA,'ZP0',self.ZP0,3), 0x06:(self.ASL,'ZP0',self.ZP0,5),
            0x08:(self.PHP,'IMP',self.IMP,3), 0x09:(self.ORA,'IMM',self.IMM,2),
            0x0A:(self.ASL,'ACC',self.ACC,2), 0x0D:(self.ORA,'ABS',self.ABS,4),
            0x0E:(self.ASL,'ABS',self.ABS,6), 0x10:(self.BPL,'REL',self.REL,2),
            0x11:(self.ORA,'IZY',self.IZY,5), 0x15:(self.ORA,'ZPX',self.ZPX,4),
            0x16:(self.ASL,'ZPX',self.ZPX,6), 0x18:(self.CLC,'IMP',self.IMP,2),
            0x19:(self.ORA,'ABY',self.ABY,4), 0x1D:(self.ORA,'ABX',self.ABX,4),
            0x1E:(self.ASL,'ABX',self.ABX,7), 0x20:(self.JSR,'ABS',self.ABS,6),
            0x21:(self.AND,'IZX',self.IZX,6), 0x24:(self.BIT,'ZP0',self.ZP0,3),
            0x25:(self.AND,'ZP0',self.ZP0,3), 0x26:(self.ROL,'ZP0',self.ZP0,5),
            0x28:(self.PLP,'IMP',self.IMP,4), 0x29:(self.AND,'IMM',self.IMM,2),
            0x2A:(self.ROL,'ACC',self.ACC,2), 0x2C:(self.BIT,'ABS',self.ABS,4),
            0x2D:(self.AND,'ABS',self.ABS,4), 0x2E:(self.ROL,'ABS',self.ABS,6),
            0x30:(self.BMI,'REL',self.REL,2), 0x31:(self.AND,'IZY',self.IZY,5),
            0x35:(self.AND,'ZPX',self.ZPX,4), 0x36:(self.ROL,'ZPX',self.ZPX,6),
            0x38:(self.SEC,'IMP',self.IMP,2), 0x39:(self.AND,'ABY',self.ABY,4),
            0x3D:(self.AND,'ABX',self.ABX,4), 0x3E:(self.ROL,'ABX',self.ABX,7),
            0x40:(self.RTI,'IMP',self.IMP,6), 0x41:(self.EOR,'IZX',self.IZX,6),
            0x45:(self.EOR,'ZP0',self.ZP0,3), 0x46:(self.LSR,'ZP0',self.ZP0,5),
            0x48:(self.PHA,'IMP',self.IMP,3), 0x49:(self.EOR,'IMM',self.IMM,2),
            0x4A:(self.LSR,'ACC',self.ACC,2), 0x4C:(self.JMP,'ABS',self.ABS,3),
            0x4D:(self.EOR,'ABS',self.ABS,4), 0x4E:(self.LSR,'ABS',self.ABS,6),
            0x50:(self.BVC,'REL',self.REL,2), 0x51:(self.EOR,'IZY',self.IZY,5),
            0x55:(self.EOR,'ZPX',self.ZPX,4), 0x56:(self.LSR,'ZPX',self.ZPX,6),
            0x58:(self.CLI,'IMP',self.IMP,2), 0x59:(self.EOR,'ABY',self.ABY,4),
            0x5D:(self.EOR,'ABX',self.ABX,4), 0x5E:(self.LSR,'ABX',self.ABX,7),
            0x60:(self.RTS,'IMP',self.IMP,6), 0x61:(self.ADC,'IZX',self.IZX,6),
            0x65:(self.ADC,'ZP0',self.ZP0,3), 0x66:(self.ROR,'ZP0',self.ZP0,5),
            0x68:(self.PLA,'IMP',self.IMP,4), 0x69:(self.ADC,'IMM',self.IMM,2),
            0x6A:(self.ROR,'ACC',self.ACC,2), 0x6C:(self.JMP,'IND',self.IND,5),
            0x6D:(self.ADC,'ABS',self.ABS,4), 0x6E:(self.ROR,'ABS',self.ABS,6),
            0x70:(self.BVS,'REL',self.REL,2), 0x71:(self.ADC,'IZY',self.IZY,5),
            0x75:(self.ADC,'ZPX',self.ZPX,4), 0x76:(self.ROR,'ZPX',self.ZPX,6),
            0x78:(self.SEI,'IMP',self.IMP,2), 0x79:(self.ADC,'ABY',self.ABY,4),
            0x7D:(self.ADC,'ABX',self.ABX,4), 0x7E:(self.ROR,'ABX',self.ABX,7),
            0x81:(self.STA,'IZX',self.IZX,6), 0x84:(self.STY,'ZP0',self.ZP0,3),
            0x85:(self.STA,'ZP0',self.ZP0,3), 0x86:(self.STX,'ZP0',self.ZP0,3),
            0x88:(self.DEY,'IMP',self.IMP,2), 0x8A:(self.TXA,'IMP',self.IMP,2),
            0x8C:(self.STY,'ABS',self.ABS,4), 0x8D:(self.STA,'ABS',self.ABS,4),
            0x8E:(self.STX,'ABS',self.ABS,4), 0x90:(self.BCC,'REL',self.REL,2),
            0x91:(self.STA,'IZY',self.IZY,6), 0x94:(self.STY,'ZPX',self.ZPX,4),
            0x95:(self.STA,'ZPX',self.ZPX,4), 0x96:(self.STX,'ZPY',self.ZPY,4),
            0x98:(self.TYA,'IMP',self.IMP,2), 0x99:(self.STA,'ABY',self.ABY,5),
            0x9A:(self.TXS,'IMP',self.IMP,2), 0x9D:(self.STA,'ABX',self.ABX,5),
            0xA0:(self.LDY,'IMM',self.IMM,2), 0xA1:(self.LDA,'IZX',self.IZX,6),
            0xA2:(self.LDX,'IMM',self.IMM,2), 0xA4:(self.LDY,'ZP0',self.ZP0,3),
            0xA5:(self.LDA,'ZP0',self.ZP0,3), 0xA6:(self.LDX,'ZP0',self.ZP0,3),
            0xA8:(self.TAY,'IMP',self.IMP,2), 0xA9:(self.LDA,'IMM',self.IMM,2),
            0xAA:(self.TAX,'IMP',self.IMP,2), 0xAC:(self.LDY,'ABS',self.ABS,4),
            0xAD:(self.LDA,'ABS',self.ABS,4), 0xAE:(self.LDX,'ABS',self.ABS,4),
            0xB0:(self.BCS,'REL',self.REL,2), 0xB1:(self.LDA,'IZY',self.IZY,5),
            0xB4:(self.LDY,'ZPX',self.ZPX,4), 0xB5:(self.LDA,'ZPX',self.ZPX,4),
            0xB6:(self.LDX,'ZPY',self.ZPY,4), 0xB8:(self.CLV,'IMP',self.IMP,2),
            0xB9:(self.LDA,'ABY',self.ABY,4), 0xBA:(self.TSX,'IMP',self.IMP,2),
            0xBC:(self.LDY,'ABX',self.ABX,4), 0xBD:(self.LDA,'ABX',self.ABX,4),
            0xBE:(self.LDX,'ABY',self.ABY,4), 0xC0:(self.CPY,'IMM',self.IMM,2),
            0xC1:(self.CMP,'IZX',self.IZX,6), 0xC4:(self.CPY,'ZP0',self.ZP0,3),
            0xC5:(self.CMP,'ZP0',self.ZP0,3), 0xC6:(self.DEC,'ZP0',self.ZP0,5),
            0xC8:(self.INY,'IMP',self.IMP,2), 0xC9:(self.CMP,'IMM',self.IMM,2),
            0xCA:(self.DEX,'IMP',self.IMP,2), 0xCC:(self.CPY,'ABS',self.ABS,4),
            0xCD:(self.CMP,'ABS',self.ABS,4), 0xCE:(self.DEC,'ABS',self.ABS,6),
            0xD0:(self.BNE,'REL',self.REL,2), 0xD1:(self.CMP,'IZY',self.IZY,5),
            0xD5:(self.CMP,'ZPX',self.ZPX,4), 0xD6:(self.DEC,'ZPX',self.ZPX,6),
            0xD8:(self.CLD,'IMP',self.IMP,2), 0xD9:(self.CMP,'ABY',self.ABY,4),
            0xDD:(self.CMP,'ABX',self.ABX,4), 0xDE:(self.DEC,'ABX',self.ABX,7),
            0xE0:(self.CPX,'IMM',self.IMM,2), 0xE1:(self.SBC,'IZX',self.IZX,6),
            0xE4:(self.CPX,'ZP0',self.ZP0,3), 0xE5:(self.SBC,'ZP0',self.ZP0,3),
            0xE6:(self.INC,'ZP0',self.ZP0,5), 0xE8:(self.INX,'IMP',self.IMP,2),
            0xE9:(self.SBC,'IMM',self.IMM,2), 0xEA:(self.NOP,'IMP',self.IMP,2),
            0xEC:(self.CPX,'ABS',self.ABS,4), 0xED:(self.SBC,'ABS',self.ABS,4),
            0xEE:(self.INC,'ABS',self.ABS,6), 0xF0:(self.BEQ,'REL',self.REL,2),
            0xF1:(self.SBC,'IZY',self.IZY,5), 0xF5:(self.SBC,'ZPX',self.ZPX,4),
            0xF6:(self.INC,'ZPX',self.ZPX,6), 0xF8:(self.SED,'IMP',self.IMP,2),
            0xF9:(self.SBC,'ABY',self.ABY,4), 0xFD:(self.SBC,'ABX',self.ABX,4),
            0xFE:(self.INC,'ABX',self.ABX,7),
        }
        self.table = [raw.get(i) for i in range(256)]
