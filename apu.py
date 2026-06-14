"""
NES APU — 方波1、方波2、三角波、噪声、DMC 五声道
输出 44100Hz 立体声 PCM，通过独立音频线程播放
"""
import numpy as np
import pygame
import threading
import time
from collections import deque

SAMPLE_RATE = 44100
CPU_FREQ    = 1789773          # NTSC CPU 时钟
FRAME_RATE  = 60
SAMPLES_PER_FRAME = SAMPLE_RATE // FRAME_RATE   # 735

# 长度计数器查找表
LENGTH_TABLE = [
    10,254, 20,  2, 40,  4, 80,  6,
   160,  8, 60, 10, 14, 12, 26, 14,
    12, 16, 24, 18, 48, 20, 96, 22,
   192, 24, 72, 26, 16, 28, 32, 30,
]

# 方波占空比序列
DUTY_SEQ = [
    [0,1,0,0,0,0,0,0],  # 12.5%
    [0,1,1,0,0,0,0,0],  # 25%
    [0,1,1,1,1,0,0,0],  # 50%
    [1,0,0,1,1,1,1,1],  # 75%
]

# 噪声周期表（NTSC）
NOISE_PERIOD = [
    4, 8, 16, 32, 64, 96, 128, 160,
    202, 254, 380, 508, 762, 1016, 2034, 4068,
]

# DMC 频率表（NTSC）
DMC_RATE = [
    428, 380, 340, 320, 286, 254, 226, 214,
    190, 160, 142, 128, 106,  84,  72,  54,
]


class Pulse:
    def __init__(self, ch):
        self.ch = ch          # 1 或 2（sweep 负数模式不同）
        self.enabled  = False
        self.duty     = 0
        self.seq_pos  = 0
        self.timer    = 0
        self.timer_lo = 0
        self.timer_hi = 0
        self.length   = 0
        self.halt     = False  # length counter halt / envelope loop
        # envelope
        self.env_start   = False
        self.env_divider = 0
        self.env_decay   = 0
        self.const_vol   = False
        self.volume      = 0
        # sweep
        self.sweep_en     = False
        self.sweep_period = 0
        self.sweep_neg    = False
        self.sweep_shift  = 0
        self.sweep_reload = False
        self.sweep_div    = 0
        self.sweep_target = 0

    def write(self, reg, val):
        if reg == 0:
            self.duty      = (val >> 6) & 3
            self.halt      = bool(val & 0x20)
            self.const_vol = bool(val & 0x10)
            self.volume    = val & 0x0F
        elif reg == 1:
            self.sweep_en     = bool(val & 0x80)
            self.sweep_period = (val >> 4) & 7
            self.sweep_neg    = bool(val & 0x08)
            self.sweep_shift  = val & 7
            self.sweep_reload = True
        elif reg == 2:
            self.timer_lo = val
            self.timer = (self.timer & 0x700) | val
        elif reg == 3:
            self.timer_hi = val & 7
            self.timer    = (val & 7) << 8 | self.timer_lo
            if self.enabled:
                self.length = LENGTH_TABLE[(val >> 3) & 0x1F]
            self.seq_pos  = 0
            self.env_start = True

    def _sweep_target(self):
        delta = self.timer >> self.sweep_shift
        if self.sweep_neg:
            return self.timer - delta - (1 if self.ch == 1 else 0)
        return self.timer + delta

    def clock_timer(self):
        if self.timer_count > 0:
            self.timer_count -= 1
        else:
            self.timer_count = self.timer
            self.seq_pos = (self.seq_pos + 1) & 7

    def clock_envelope(self):
        if self.env_start:
            self.env_start   = False
            self.env_decay   = 15
            self.env_divider = self.volume
        else:
            if self.env_divider > 0:
                self.env_divider -= 1
            else:
                self.env_divider = self.volume
                if self.env_decay > 0:
                    self.env_decay -= 1
                elif self.halt:
                    self.env_decay = 15

    def clock_length(self):
        if not self.halt and self.length > 0:
            self.length -= 1

    def clock_sweep(self):
        target = self._sweep_target()
        if self.sweep_div == 0 and self.sweep_en and self.sweep_shift > 0 \
                and self.timer >= 8 and target <= 0x7FF:
            self.timer = target
        if self.sweep_div == 0 or self.sweep_reload:
            self.sweep_div    = self.sweep_period
            self.sweep_reload = False
        else:
            self.sweep_div -= 1

    def sample(self):
        target = self._sweep_target()
        if not self.enabled or self.length == 0:
            return 0
        if self.timer < 8 or target > 0x7FF:
            return 0
        if not DUTY_SEQ[self.duty][self.seq_pos]:
            return 0
        return self.env_decay if not self.const_vol else self.volume

    def reset(self):
        self.timer_count = 0


class Triangle:
    SEQ = [15,14,13,12,11,10,9,8,7,6,5,4,3,2,1,0,
            0, 1, 2, 3, 4, 5,6,7,8,9,10,11,12,13,14,15]

    def __init__(self):
        self.enabled      = False
        self.halt         = False
        self.linear_load  = 0
        self.linear       = 0
        self.linear_reload= False
        self.length       = 0
        self.timer        = 0
        self.timer_count  = 0
        self.seq_pos      = 0

    def write(self, reg, val):
        if reg == 0:
            self.halt        = bool(val & 0x80)
            self.linear_load = val & 0x7F
        elif reg == 2:
            self.timer = (self.timer & 0x700) | val
        elif reg == 3:
            self.timer = (self.timer & 0x0FF) | ((val & 7) << 8)
            if self.enabled:
                self.length = LENGTH_TABLE[(val >> 3) & 0x1F]
            self.linear_reload = True

    def clock_timer(self):
        if self.timer_count > 0:
            self.timer_count -= 1
        else:
            self.timer_count = self.timer
            if self.length > 0 and self.linear > 0:
                self.seq_pos = (self.seq_pos + 1) & 31

    def clock_linear(self):
        if self.linear_reload:
            self.linear = self.linear_load
        elif self.linear > 0:
            self.linear -= 1
        if not self.halt:
            self.linear_reload = False

    def clock_length(self):
        if not self.halt and self.length > 0:
            self.length -= 1

    def sample(self):
        if not self.enabled or self.length == 0 or self.linear == 0:
            return 0
        return self.SEQ[self.seq_pos]


class Noise:
    def __init__(self):
        self.enabled     = False
        self.halt        = False
        self.mode        = False
        self.period_idx  = 0
        self.timer_count = 0
        self.length      = 0
        self.shift       = 1
        self.const_vol   = False
        self.volume      = 0
        self.env_start   = False
        self.env_divider = 0
        self.env_decay   = 0

    def write(self, reg, val):
        if reg == 0:
            self.halt      = bool(val & 0x20)
            self.const_vol = bool(val & 0x10)
            self.volume    = val & 0x0F
        elif reg == 2:
            self.mode       = bool(val & 0x80)
            self.period_idx = val & 0x0F
        elif reg == 3:
            if self.enabled:
                self.length = LENGTH_TABLE[(val >> 3) & 0x1F]
            self.env_start = True

    def clock_timer(self):
        if self.timer_count > 0:
            self.timer_count -= 1
        else:
            self.timer_count = NOISE_PERIOD[self.period_idx]
            bit = 6 if self.mode else 1
            feedback = (self.shift & 1) ^ ((self.shift >> bit) & 1)
            self.shift = (self.shift >> 1) | (feedback << 14)

    def clock_envelope(self):
        if self.env_start:
            self.env_start   = False
            self.env_decay   = 15
            self.env_divider = self.volume
        else:
            if self.env_divider > 0:
                self.env_divider -= 1
            else:
                self.env_divider = self.volume
                if self.env_decay > 0:
                    self.env_decay -= 1
                elif self.halt:
                    self.env_decay = 15

    def clock_length(self):
        if not self.halt and self.length > 0:
            self.length -= 1

    def sample(self):
        if not self.enabled or self.length == 0 or (self.shift & 1):
            return 0
        return self.env_decay if not self.const_vol else self.volume


class DMC:
    def __init__(self):
        self.enabled     = False
        self.irq_en      = False
        self.loop        = False
        self.rate_idx    = 0
        self.direct      = 0
        self.sample_addr = 0
        self.sample_len  = 0
        self.output      = 0
        self.timer_count = 0
        self.bytes_left  = 0
        self.cur_addr    = 0
        self.shift       = 0
        self.bits_left   = 0
        self.bus         = None
        self.silence     = True

    def write(self, reg, val):
        if reg == 0:
            self.irq_en   = bool(val & 0x80)
            self.loop     = bool(val & 0x40)
            self.rate_idx = val & 0x0F
        elif reg == 1:
            self.direct = val & 0x7F
            self.output = self.direct
        elif reg == 2:
            self.sample_addr = 0xC000 | (val << 6)
        elif reg == 3:
            self.sample_len = (val << 4) | 1

    def clock_timer(self):
        if self.timer_count > 0:
            self.timer_count -= 1
            return
        self.timer_count = DMC_RATE[self.rate_idx]
        if not self.silence:
            if self.shift & 1:
                if self.output <= 125: self.output += 2
            else:
                if self.output >= 2:   self.output -= 2
            self.shift >>= 1
        self.bits_left -= 1
        if self.bits_left == 0:
            self.bits_left = 8
            if self.bytes_left == 0:
                self.silence = True
                if self.loop:
                    self.cur_addr  = self.sample_addr
                    self.bytes_left = self.sample_len
            if self.bytes_left > 0 and self.bus:
                self.shift      = self.bus.read(self.cur_addr)
                self.silence    = False
                self.cur_addr   = (self.cur_addr + 1) | 0x8000
                self.bytes_left -= 1

    def sample(self):
        return self.output


class APU:
    def __init__(self):
        self.pulse1   = Pulse(1)
        self.pulse2   = Pulse(2)
        self.triangle = Triangle()
        self.noise    = Noise()
        self.dmc      = DMC()

        for p in (self.pulse1, self.pulse2):
            p.reset()

        self.frame_counter  = 0
        self.frame_mode     = 0    # 0=4-step, 1=5-step
        self.frame_irq_inh  = True
        self.irq_pending    = False

        # 采样累加器
        self._cycle       = 0
        self._acc         = 0.0
        self._step        = CPU_FREQ / SAMPLE_RATE
        self._frame_buf   = []

        # 混音查找表（线性近似，避免除法）
        self._pulse_table = [0.0] + [95.52 / (8128.0/i + 100) for i in range(1, 31)]
        self._tnd_table   = [0.0] + [163.67 / (24329.0/i + 100) for i in range(1, 203)]

        # 样本队列：主线程写入，音频线程消费
        self._sample_deque = deque()
        # 最大缓冲 ~333ms，防止游戏卡顿时队列无限增长
        self._MAX_SAMPLES = SAMPLES_PER_FRAME * 20

        # pygame 音频（小硬件 buffer 降低延迟）
        pygame.mixer.pre_init(frequency=SAMPLE_RATE, size=-16, channels=2, buffer=512)
        pygame.mixer.init()

        # 启动音频线程
        self._audio_stop = False
        self._audio_thread = threading.Thread(target=self._audio_loop, daemon=True)
        self._audio_thread.start()

    def write(self, addr, val):
        if   addr < 0x4004: self.pulse1.write(addr - 0x4000, val)
        elif addr < 0x4008: self.pulse2.write(addr - 0x4004, val)
        elif addr < 0x400C: self.triangle.write(addr - 0x4008, val)
        elif addr < 0x4010: self.noise.write(addr - 0x400C, val)
        elif addr < 0x4014: self.dmc.write(addr - 0x4010, val)
        elif addr == 0x4015:
            self.pulse1.enabled   = bool(val & 0x01)
            self.pulse2.enabled   = bool(val & 0x02)
            self.triangle.enabled = bool(val & 0x04)
            self.noise.enabled    = bool(val & 0x08)
            self.dmc.enabled      = bool(val & 0x10)
            if not self.pulse1.enabled:   self.pulse1.length   = 0
            if not self.pulse2.enabled:   self.pulse2.length   = 0
            if not self.triangle.enabled: self.triangle.length = 0
            if not self.noise.enabled:    self.noise.length    = 0
            if not self.dmc.enabled:      self.dmc.bytes_left  = 0
            self.irq_pending = False
        elif addr == 0x4017:
            self.frame_mode    = (val >> 7) & 1
            self.frame_irq_inh = bool(val & 0x40)
            self.frame_counter = 0
            if self.frame_mode:
                self._clock_half()
                self._clock_quarter()

    def read_status(self):
        s = 0
        if self.pulse1.length   > 0: s |= 0x01
        if self.pulse2.length   > 0: s |= 0x02
        if self.triangle.length > 0: s |= 0x04
        if self.noise.length    > 0: s |= 0x08
        if self.dmc.bytes_left  > 0: s |= 0x10
        if self.irq_pending:         s |= 0x40
        self.irq_pending = False
        return s

    def _clock_quarter(self):
        self.pulse1.clock_envelope()
        self.pulse2.clock_envelope()
        self.noise.clock_envelope()
        self.triangle.clock_linear()

    def _clock_half(self):
        self.pulse1.clock_length();  self.pulse1.clock_sweep()
        self.pulse2.clock_length();  self.pulse2.clock_sweep()
        self.triangle.clock_length()
        self.noise.clock_length()

    def _mix(self):
        p1 = self.pulse1.sample()
        p2 = self.pulse2.sample()
        tr = self.triangle.sample()
        no = self.noise.sample()
        dm = self.dmc.sample()
        pulse_out = self._pulse_table[p1 + p2]
        tnd_out   = self._tnd_table[3*tr + 2*no + dm]
        return pulse_out + tnd_out   # 0.0~1.0

    def clock(self):
        """每个 CPU 周期调用一次"""
        self._cycle += 1

        # 定时器（方波每个CPU周期，三角/噪声每个CPU周期）
        self.pulse1.clock_timer()
        self.pulse2.clock_timer()
        self.triangle.clock_timer()
        self.noise.clock_timer()
        self.dmc.clock_timer()

        # 帧计数器（每个CPU周期）
        fc = self._cycle
        if self.frame_mode == 0:   # 4-step: 3728.5, 7456.5, 11185.5, 14914.5
            if   fc == 3729:  self._clock_quarter()
            elif fc == 7457:  self._clock_quarter(); self._clock_half()
            elif fc == 11186: self._clock_quarter()
            elif fc == 14915:
                self._clock_quarter(); self._clock_half()
                if not self.frame_irq_inh: self.irq_pending = True
                self._cycle = 0
        else:                      # 5-step: 3728.5, 7456.5, 11185.5, 18640.5
            if   fc == 3729:  self._clock_quarter()
            elif fc == 7457:  self._clock_quarter(); self._clock_half()
            elif fc == 11186: self._clock_quarter()
            elif fc == 18641: self._clock_quarter(); self._clock_half(); self._cycle = 0

        # 采样输出
        self._acc += 1
        if self._acc >= self._step:
            self._acc -= self._step
            self._frame_buf.append(self._mix())

    def _audio_loop(self):
        """独立音频线程：从队列取样本 → 滤波 → 送 pygame，不受帧率影响"""
        channel = pygame.mixer.Channel(0)
        CHUNK = SAMPLES_PER_FRAME * 4      # 每次处理 4 帧 ≈ 66ms
        # 线程本地滤波器状态
        hp1, hp2, lp = 0.0, 0.0, 0.0
        hp1k, hp2k, lpk = 0.9996, 0.9979, 0.85

        while not self._audio_stop:
            buf = self._sample_deque
            if len(buf) < CHUNK:
                time.sleep(0.004)          # 等待更多样本
                continue

            # 取出一块样本
            chunk = [buf.popleft() for _ in range(CHUNK)]

            # 滤波（高通90Hz → 高通440Hz → 低通14kHz）
            out = np.empty(CHUNK, dtype=np.float32)
            for i, x in enumerate(chunk):
                h1 = x - hp1;  hp1 = x - hp1k * h1
                h2 = h1 - hp2; hp2 = h1 - hp2k * h2
                lv = lpk * lp + (1.0 - lpk) * h2; lp = lv
                out[i] = lv

            out = np.clip(out * 0.75, -1.0, 1.0)
            pcm = (out * 32767).astype(np.int16)
            pcm = np.column_stack((pcm, pcm))
            snd = pygame.sndarray.make_sound(pcm)

            # 等到 queue 槽位空出来再提交（不丢弃任何块）
            while channel.get_queue() is not None and not self._audio_stop:
                time.sleep(0.002)

            if not channel.get_busy():
                channel.play(snd)
            else:
                channel.queue(snd)

    def flush(self):
        """每帧结束后调用：把本帧样本追加到队列，音频线程自行消费"""
        if not self._frame_buf:
            return
        buf = self._sample_deque
        buf.extend(self._frame_buf)
        self._frame_buf.clear()
        # 队列过长（游戏卡顿）时丢弃旧样本，防止延迟堆积
        while len(buf) > self._MAX_SAMPLES:
            buf.popleft()
