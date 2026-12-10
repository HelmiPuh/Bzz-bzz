import collections
import queue
import threading

import numpy as np
import sounddevice as sd

SR = 48000
BLOCK = 480
DB_MIN, DB_MAX = -100.0, 0.0


def rms_db(x):
    return float(20.0 * np.log10(np.sqrt(np.mean(x * x)) + 1e-9))


class RNNoiseDenoiser:
    name = "RNNoise"

    def __init__(self):
        from pyrnnoise import RNNoise
        self._d = RNNoise(sample_rate=SR)
        self._out = np.zeros(0, np.float32)

        produced = 0
        for _ in range(6):
            y, _p = self.process(np.zeros(BLOCK, np.float32) + 1e-4)
            produced += len(y)
        if produced < 3 * BLOCK:
            raise RuntimeError("rnnoise returned too little audio")
        self._out = np.zeros(0, np.float32)

    def process(self, x):
        pcm = (np.clip(x, -1.0, 1.0) * 32767.0).astype(np.int16)[None, :]
        probs = []
        chunks = []
        for p, fr in self._d.denoise_chunk(pcm, partial=False):
            probs.append(float(np.mean(p)))
            chunks.append(np.asarray(fr).reshape(-1).astype(np.float32) / 32768.0)
        if chunks:
            self._out = np.concatenate([self._out] + chunks)
        n = len(x)
        if len(self._out) >= n:
            y, self._out = self._out[:n], self._out[n:]
        else:
            y = np.zeros(n, np.float32)
            y[: len(self._out)] = self._out
            self._out = self._out[:0]
        return y, (max(probs) if probs else None)


class SpectralDenoiser:
    name = "Встроенный"

    def __init__(self):
        n = BLOCK
        self.n = n
        self.win = np.sin(np.pi * (np.arange(2 * n) + 0.5) / (2 * n)).astype(np.float32)
        self.prev = np.zeros(n, np.float32)
        self.tail = np.zeros(n, np.float32)
        self.ps = None
        self.noise = None
        self.g = None

    def process(self, x):
        n = self.n
        frame = np.concatenate([self.prev, x]).astype(np.float32)
        self.prev = x.copy()
        spec = np.fft.rfft(frame * self.win)
        p = (spec.real ** 2 + spec.imag ** 2) + 1e-12
        if self.ps is None:
            self.ps, self.noise, self.g = p.copy(), p.copy(), np.ones_like(p)
        self.ps = 0.8 * self.ps + 0.2 * p
        self.noise = np.minimum(self.ps, self.noise * 1.002)
        g = np.clip(1.0 - 1.6 * self.noise / self.ps, 0.25, 1.0)
        self.g = 0.5 * self.g + 0.5 * g
        y = np.fft.irfft(spec * self.g, 2 * n).astype(np.float32) * self.win
        out = y[:n] + self.tail
        self.tail = y[n:]
        return out, None


def make_denoiser():
    try:
        return RNNoiseDenoiser()
    except Exception:
        return SpectralDenoiser()


def _hostapi():
    apis = sd.query_hostapis()
    for i, a in enumerate(apis):
        if "WASAPI" in a["name"]:
            return i
    return sd.query_devices(kind="input")["hostapi"]


def list_devices(kind):
    api = _hostapi()
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices())
            if d["hostapi"] == api and d[key] > 0]


def default_device(kind):
    api = sd.query_hostapis(_hostapi())
    idx = api["default_input_device" if kind == "input" else "default_output_device"]
    return idx if idx is not None and idx >= 0 else None


def _extra(dev):
    try:
        info = sd.query_devices(dev)
        if "WASAPI" in sd.query_hostapis(info["hostapi"])["name"]:
            return sd.WasapiSettings(auto_convert=True)
    except Exception:
        pass
    return None


class Sink:
    PRIME = 3
    MAXQ = 10

    def __init__(self, device):
        ch = 2 if sd.query_devices(device)["max_output_channels"] >= 2 else 1
        self.q = collections.deque()
        self.buf = np.zeros(0, np.float32)
        self.primed = False
        self.stream = sd.OutputStream(
            samplerate=SR, device=device, channels=ch, dtype="float32",
            blocksize=BLOCK, latency=0.05, extra_settings=_extra(device),
            callback=self._cb)
        self.stream.start()

    def _cb(self, outdata, frames, _t, _status):
        if not self.primed:
            if len(self.q) >= self.PRIME:
                self.primed = True
            else:
                outdata[:] = 0
                return
        buf = self.buf
        while len(buf) < frames and self.q:
            buf = np.concatenate((buf, self.q.popleft()))
        if len(buf) >= frames:
            chunk, self.buf = buf[:frames], buf[frames:]
        else:
            chunk = np.zeros(frames, np.float32)
            chunk[: len(buf)] = buf
            self.buf = buf[:0]
            self.primed = False
        outdata[:] = chunk[:, None]

    def push(self, block):
        self.q.append(block)
        if len(self.q) > self.MAXQ:
            while len(self.q) > self.PRIME + 1:
                self.q.popleft()

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


class Engine:
    HOLD_BLOCKS = 40
    LOOKAHEAD = 3
    GATE_FLOOR = 0.03
    RELEASE = 0.05

    def __init__(self):
        self.mic_gain = 1.0
        self.monitor_gain = 1.0
        self.threshold_db = -50.0
        self.auto = True
        self.denoise = True
        self.level_db = DB_MIN
        self.gate_open = False
        self.error = ""
        self.denoiser = make_denoiser()
        self.engine_name = self.denoiser.name

        self._in = None
        self._out = None
        self._mon = None
        self._mon_dev = None
        self._q = queue.Queue(maxsize=50)
        self._thread = None
        self._alive = False
        self._g = 0.0
        self._hold = 0
        self._delay = collections.deque()
        self._rec = None
        self._floor = None
        self._n = 0


    def start(self, in_dev, out_dev, mon_dev):
        self.stop()
        self.error = ""
        self._mon_dev = mon_dev
        self._delay.clear()
        try:
            if out_dev is not None:
                self._out = Sink(out_dev)
            if in_dev is None:
                raise RuntimeError("Микрофон не выбран")
            self._alive = True
            self._thread = threading.Thread(target=self._worker, daemon=True)
            self._thread.start()
            self._in = sd.InputStream(
                samplerate=SR, device=in_dev, channels=1, dtype="float32",
                blocksize=BLOCK, latency="low", extra_settings=_extra(in_dev),
                callback=self._in_cb)
            self._in.start()
            return True
        except Exception as e:
            self.error = str(e)
            self.stop()
            return False

    def stop(self):
        self._alive = False
        for s in (self._in,):
            if s is not None:
                try:
                    s.stop()
                    s.close()
                except Exception:
                    pass
        self._in = None
        for name in ("_out", "_mon"):
            s = getattr(self, name)
            if s is not None:
                s.close()
            setattr(self, name, None)
        self.level_db = DB_MIN
        self.gate_open = False

    def set_monitor(self, on):
        if on and self._mon is None and self._mon_dev is not None:
            try:
                self._mon = Sink(self._mon_dev)
            except Exception as e:
                self.error = str(e)
                return False
        if not on and self._mon is not None:
            self._mon.close()
            self._mon = None
        return True


    def _in_cb(self, indata, _frames, _t, _status):
        try:
            self._q.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def _worker(self):
        while self._alive:
            try:
                x = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._process(x)
            except Exception as e:
                self.error = str(e)

    def _process(self, x):
        x = np.clip(x * self.mic_gain, -1.0, 1.0).astype(np.float32)
        prob = None
        if self.denoise:
            try:
                y, prob = self.denoiser.process(x)
            except Exception:
                self.denoiser = SpectralDenoiser()
                self.engine_name = self.denoiser.name
                y, prob = self.denoiser.process(x)
        else:
            y = x

        lvl = rms_db(y)
        self.level_db = max(lvl, self.level_db - 0.8)
        self._n += 1
        if self._n > 10:
            lvl_f = max(lvl, -85.0)
            self._floor = lvl_f if self._floor is None else min(self._floor + 0.05, lvl_f)

        was_open = self.gate_open
        if self.auto:
            if prob is not None:
                voice = prob > (0.15 if was_open else 0.5)
            else:
                voice = self._floor is not None and lvl > self._floor + (6.0 if was_open else 10.0)
        else:
            voice = lvl > self.threshold_db - (4.0 if was_open else 0.0)

        if voice:
            self._hold = self.HOLD_BLOCKS
        elif self._hold > 0:
            self._hold -= 1
            voice = True
        self.gate_open = voice


        self._delay.append((x, y))
        if len(self._delay) <= self.LOOKAHEAD:
            return
        xd, yd = self._delay.popleft()

        g0 = self._g
        g1 = 1.0 if voice else max(self.GATE_FLOOR, g0 - self.RELEASE)
        ramp = np.linspace(g0, g1, len(yd), dtype=np.float32)
        self._g = g1
        out = yd * ramp
        out = (0.95 * np.tanh(out / 0.95)).astype(np.float32)

        rec = self._rec
        if rec is not None:
            rec[0].append(xd)
            rec[1].append(out)
        if self._out is not None:
            self._out.push(out)
        mon = self._mon
        if mon is not None:
            mon.push(np.clip(out * self.monitor_gain, -1.0, 1.0))


    def rec_start(self):
        self._rec = ([], [])

    def rec_stop(self, path_raw, path_proc):
        rec, self._rec = self._rec, None
        if not rec or not rec[0]:
            return False
        import wave
        for lst, path in ((rec[0], path_raw), (rec[1], path_proc)):
            pcm = (np.clip(np.concatenate(lst), -1, 1) * 32767).astype(np.int16)
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SR)
                w.writeframes(pcm.tobytes())
        return True
