# level_overlay.py
# Always-on-top Fluid Voice / Wispr Flow overlay: a rounded pill with a live
# waveform, recording timer, and streaming transcript. Failures show their
# reason here (not just a tray balloon) because Windows Focus Assist swallows
# balloons. All Tk work is marshalled onto the overlay's own thread via _call().

import logging
import math
import sys
import threading
import time
from typing import Callable, Optional

from .ui_theme import (
    ACCENT, BG, BG_PILL, BORDER, CYAN, ERROR, FG, FG_DIM, FG_MUTED,
    RECORD, SUCCESS, TRANSPARENT_KEY, WAVE, WAVE_HOT, ui_font,
)

logger = logging.getLogger(__name__)

# Compact = Wispr pill. Medium = live transcript. Large = Fluid control surface.
SIZE_PRESETS = {
    'compact': {'width': 340, 'height': 56, 'bars': 22, 'lines': 1, 'chip': False},
    'medium':  {'width': 468, 'height': 100, 'bars': 30, 'lines': 2, 'chip': False},
    'large':   {'width': 580, 'height': 158, 'bars': 36, 'lines': 3, 'chip': True},
}


def normalize_size(name: str) -> str:
    key = (name or '').strip().lower()
    return key if key in SIZE_PRESETS else 'medium'


def format_elapsed(seconds: float) -> str:
    # 0:07 style, matching the dictation HUDs people already know.
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    return f'{minutes}:{secs:02d}'


def lerp_hex(start: str, end: str, t: float) -> str:
    t = max(0.0, min(1.0, t))

    def _rgb(hex_color: str):
        h = hex_color.lstrip('#')
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)

    r1, g1, b1 = _rgb(start)
    r2, g2, b2 = _rgb(end)
    return '#{:02x}{:02x}{:02x}'.format(
        int(r1 + (r2 - r1) * t),
        int(g1 + (g2 - g1) * t),
        int(b1 + (b2 - b1) * t),
    )


def compute_waveform_heights(level: float, t: float, prev: list,
                             mode: str = 'recording') -> list:
    # Organic Wispr-style bars: taller in the middle, fast attack / slow
    # release, a traveling ridge while Whisper is thinking.
    n = len(prev) if prev else SIZE_PRESETS['medium']['bars']
    if not prev or len(prev) != n:
        prev = [0.08] * n
    level = max(0.0, min(1.0, float(level)))
    out = [0.0] * n

    if mode == 'processing':
        for i in range(n):
            pos = i / max(n - 1, 1)
            ridge = 0.5 + 0.5 * math.sin((pos * 2.6 + t * 2.4) * math.pi)
            target = 0.10 + 0.58 * ridge * ridge
            out[i] = prev[i] * 0.70 + target * 0.30
        return out

    if mode in ('flash', 'hidden'):
        for i in range(n):
            out[i] = prev[i] * 0.84
        return out

    for i in range(n):
        x = (i + 0.5) / n
        envelope = 0.32 + 0.68 * (math.sin(math.pi * x) ** 0.62)
        phase = t * 8.2 + i * 0.49
        chatter = (
            0.42 * abs(math.sin(phase))
            + 0.33 * abs(math.sin(phase * 1.71 + 0.35))
            + 0.25 * abs(math.sin(phase * 0.39 + i * 0.18))
        )
        breath = 0.07 + 0.05 * abs(math.sin(t * 1.55 + i * 0.14))
        spoken = level * (0.16 + 0.84 * chatter)
        target = (breath + spoken) * envelope
        alpha = 0.46 if target > prev[i] else 0.16
        out[i] = prev[i] * (1.0 - alpha) + target * alpha
    return out


def _rounded_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
    # Smooth polygon approximates a capsule; real HWND rounding is chroma-keyed.
    radius = min(radius, abs(x2 - x1) / 2, abs(y2 - y1) / 2)
    points = [
        x1 + radius, y1,
        x2 - radius, y1,
        x2, y1,
        x2, y1 + radius,
        x2, y2 - radius,
        x2, y2,
        x2 - radius, y2,
        x1 + radius, y2,
        x1, y2,
        x1, y2 - radius,
        x1, y1 + radius,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=36, **kwargs)


class LevelOverlay:
    POSITIONS = {
        'bottom-center': 'BC',
        'bottom-right': 'BR',
        'bottom-left': 'BL',
        'top-center': 'TC',
        'top-right': 'TR',
        'top-left': 'TL',
    }
    LEVEL_AMP = 25.0
    UPDATE_HZ = 30
    FLASH_MS = 420
    MAX_ALPHA = 0.96

    def __init__(self, level_provider: Callable[[], float],
                 click_through: bool = True,
                 position: str = 'bottom-center',
                 size: str = 'medium',
                 show_timer: bool = True,
                 offset_px: int = 72):
        self.level_provider = level_provider
        self.click_through = click_through
        self.position = position if position in self.POSITIONS else 'bottom-center'
        self.size = normalize_size(size)
        self.show_timer = bool(show_timer)
        try:
            self.offset_px = max(16, int(offset_px))
        except (TypeError, ValueError):
            self.offset_px = 72

        self.root: Optional[object] = None
        self.canvas = None
        self._thread = None
        self._ready = threading.Event()
        self._mode = 'hidden'
        self._bar_heights = [0.08] * self._preset()['bars']
        self._streaming_text = ''
        self._displayed_chars = 0
        self._flash_color = None
        self._flash_message = None
        self._update_after_id = None
        self._alpha = 0.0
        self._target_alpha = 0.0
        self._slide = 0.0
        self._record_started = 0.0
        self._t0 = time.monotonic()
        self._available = self._check_tk()

    def _preset(self) -> dict:
        return SIZE_PRESETS[self.size]

    @property
    def WIDTH(self) -> int:
        return self._preset()['width']

    @property
    def HEIGHT(self) -> int:
        return self._preset()['height']

    def _check_tk(self) -> bool:
        try:
            import tkinter  # noqa
            return True
        except ImportError:
            logger.info("Tkinter not available; level overlay disabled")
            return False

    def start(self):
        if not self._available or (self._thread and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name='level-overlay')
        self._thread.start()
        self._ready.wait(timeout=2.0)

    def show_recording(self):
        self._call(lambda: self._set_mode('recording'))

    def show_processing(self):
        self._call(lambda: self._set_mode('processing'))

    def hide(self):
        self._call(lambda: self._set_mode('hidden'))

    def flash_success(self):
        self._flash(SUCCESS)

    def flash_failure(self, message: str = None):
        # Hold a reason in the pill so it's readable; tray balloons are often eaten.
        self._flash(ERROR, message)

    def set_streaming_text(self, text: str):
        new_text = (text or '').strip()
        if new_text == self._streaming_text:
            return
        if not new_text.startswith(self._streaming_text):
            self._displayed_chars = 0
        self._streaming_text = new_text
        self._call(self._tick_typewriter)

    def set_position(self, name: str):
        if name not in self.POSITIONS:
            return
        self.position = name
        self._call(self._position)

    def set_size(self, name: str):
        self.size = normalize_size(name)
        self._bar_heights = [0.08] * self._preset()['bars']
        self._call(self._apply_geometry)

    def set_show_timer(self, enabled: bool):
        self.show_timer = bool(enabled)

    def set_offset_px(self, offset_px: int):
        try:
            self.offset_px = max(16, int(offset_px))
        except (TypeError, ValueError):
            return
        self._call(self._position)

    def shutdown(self):
        if not self.root:
            return
        try:
            self.root.after(0, self.root.destroy)
        except Exception:
            pass

    def _call(self, fn):
        if not self._available or not self.root:
            return
        try:
            self.root.after(0, fn)
        except Exception as e:
            logger.debug(f"Overlay call failed: {e}")

    def _set_mode(self, mode: str):
        self._mode = mode
        if mode == 'hidden':
            self._streaming_text = ''
            self._displayed_chars = 0
            self._flash_message = None
            self._target_alpha = 0.0
        else:
            try:
                self.root.deiconify()
            except Exception:
                pass
            self._target_alpha = self.MAX_ALPHA
            self._slide = 10.0
            if mode == 'recording':
                self._displayed_chars = 0
                self._flash_message = None
                self._record_started = time.monotonic()
                self._bar_heights = [0.08] * self._preset()['bars']
        self._ensure_loop()

    def _flash(self, color: str, message: str = None):
        if not self._available:
            return

        def do():
            if not self.root:
                return
            self._mode = 'flash'
            self._flash_color = color
            self._flash_message = message
            self._target_alpha = self.MAX_ALPHA
            try:
                self.root.deiconify()
            except Exception:
                pass
            self._ensure_loop()
            hold = 2000 if message else self.FLASH_MS
            try:
                self.root.after(hold, lambda: self._set_mode('hidden'))
            except Exception:
                pass
        self._call(do)

    def _tick_typewriter(self):
        if self._mode not in ('recording', 'processing'):
            return
        target = self._streaming_text
        if self._displayed_chars >= len(target):
            return
        self._displayed_chars = min(len(target), self._displayed_chars + 4)
        if self._displayed_chars < len(target) and self.root:
            try:
                self.root.after(16, self._tick_typewriter)
            except Exception:
                pass

    def _ensure_loop(self):
        if self._update_after_id is not None:
            return
        self._update_loop()

    def _run(self):
        try:
            import tkinter as tk
            self.root = tk.Tk()
            self.root.withdraw()
            self.root.overrideredirect(True)
            self.root.attributes('-topmost', True)
            try:
                self.root.attributes('-alpha', 0.0)
            except Exception:
                pass

            hole = self._chroma_color()
            self.root.configure(bg=hole)
            self.canvas = tk.Canvas(self.root, width=self.WIDTH, height=self.HEIGHT,
                                    bg=hole, highlightthickness=0, borderwidth=0)
            self.canvas.pack(fill='both', expand=True)
            self._apply_transparency()
            self._position()
            self._make_click_through()
            self._ready.set()
            self.root.mainloop()
        except Exception as e:
            logger.warning(f"Level overlay crashed: {e}")
            self._available = False
            self._ready.set()

    def _chroma_color(self) -> str:
        # Magenta is punched out on Windows; elsewhere keep a dark fill so the
        # overlay never flashes a keyed color the compositor cannot hide.
        if sys.platform == 'win32':
            return TRANSPARENT_KEY
        if sys.platform == 'darwin':
            return 'systemTransparent'
        return BG

    def _apply_transparency(self):
        if sys.platform == 'win32':
            try:
                self.root.attributes('-transparentcolor', TRANSPARENT_KEY)
            except Exception:
                pass
        elif sys.platform == 'darwin':
            try:
                self.root.wm_attributes('-transparent', True)
            except Exception:
                pass

    def _apply_geometry(self):
        if not self.canvas:
            return
        try:
            self.canvas.config(width=self.WIDTH, height=self.HEIGHT)
        except Exception:
            pass
        self._position()

    def _position(self):
        try:
            self.root.update_idletasks()
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            margin = self.offset_px
            top_margin = 52
            x_margin = 28
            pos = self.POSITIONS[self.position]
            if pos.startswith('B'):
                y = screen_h - self.HEIGHT - margin
            else:
                y = top_margin
            if pos.endswith('C'):
                x = (screen_w - self.WIDTH) // 2
            elif pos.endswith('R'):
                x = screen_w - self.WIDTH - x_margin
            else:
                x = x_margin
            y = int(y - self._slide)
            self.root.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+{y}")
        except Exception as e:
            logger.debug(f"Position failed: {e}")

    def _make_click_through(self):
        if not self.click_through or sys.platform != 'win32':
            return
        try:
            import ctypes
            hwnd = self.root.winfo_id()
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x80000
            WS_EX_TRANSPARENT = 0x20
            user32 = ctypes.windll.user32
            current = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, current | WS_EX_LAYERED | WS_EX_TRANSPARENT)
        except Exception as e:
            logger.debug(f"Click-through setup failed: {e}")

    def _update_loop(self):
        if not self.root:
            self._update_after_id = None
            return

        try:
            level = float(self.level_provider())
        except Exception:
            level = 0.0
        amplified = min(1.0, max(0.0, level * self.LEVEL_AMP))

        now = time.monotonic()
        t = now - self._t0
        mode = self._mode
        self._bar_heights = compute_waveform_heights(
            amplified, t, self._bar_heights, mode=mode if mode != 'flash' else 'flash',
        )

        # Ease alpha and the 10px entrance slide so the pill doesn't pop.
        self._alpha += (self._target_alpha - self._alpha) * 0.22
        self._slide += (0.0 - self._slide) * 0.20
        try:
            self.root.attributes('-alpha', max(0.0, min(1.0, self._alpha)))
        except Exception:
            pass

        if mode == 'hidden' and self._alpha < 0.03:
            try:
                self.root.withdraw()
            except Exception:
                pass
            self._alpha = 0.0
            self._update_after_id = None
            return

        self._draw(t, amplified)
        if abs(self._slide) > 0.4:
            self._position()

        try:
            self._update_after_id = self.root.after(
                int(1000 / self.UPDATE_HZ), self._update_loop)
        except Exception:
            self._update_after_id = None

    def _visible_transcript(self) -> str:
        preset = self._preset()
        if self._mode == 'processing' and not self._streaming_text:
            return 'Transcribing with Whisper…'
        if self._mode == 'flash':
            if self._flash_message:
                return self._flash_message
            if self._flash_color == SUCCESS:
                return 'Pasted'
            return 'Couldn’t dictate'
        if self._streaming_text:
            visible = self._streaming_text[:self._displayed_chars]
            max_chars = 36 if preset['lines'] == 1 else 54 * preset['lines']
            if len(visible) > max_chars:
                return '…' + visible[-(max_chars - 1):]
            return visible
        if self._mode == 'recording':
            return 'Listening…'
        if self._mode == 'processing':
            return 'Transcribing…'
        return ''

    def _status_label(self) -> str:
        if self._mode == 'processing':
            return 'Transcribing'
        if self._mode == 'flash':
            return 'Done' if self._flash_color == SUCCESS else 'Missed'
        return 'Listening'

    def _draw(self, t: float, level: float):
        if not self.canvas:
            return
        try:
            c = self.canvas
            c.delete('all')
            w, h = self.WIDTH, self.HEIGHT
            preset = self._preset()
            pad = 3
            radius = (h - 2 * pad) / 2
            fill = BG_PILL
            ring = BORDER
            if self._mode == 'flash' and self._flash_color:
                fill = lerp_hex(BG_PILL, self._flash_color, 0.18)
                ring = self._flash_color
            elif self._mode == 'recording':
                ring = lerp_hex(BORDER, RECORD, 0.35 + 0.25 * abs(math.sin(t * 3.2)))
            elif self._mode == 'processing':
                ring = lerp_hex(BORDER, ACCENT, 0.45)

            _rounded_rect(c, pad, pad, w - pad, h - pad, radius,
                          fill=fill, outline=ring, width=1)

            inner_left = 18
            inner_right = w - 18
            compact = self.size == 'compact'

            # Status cluster: pulsing mic (or spinner) + label + timer.
            pulse_x = inner_left + 8
            pulse_y = 20 if not compact else h / 2
            if self._mode == 'processing':
                angle = (t * 260) % 360
                c.create_arc(pulse_x - 7, pulse_y - 7, pulse_x + 7, pulse_y + 7,
                             start=angle, extent=280, style='arc',
                             outline=ACCENT, width=2)
            else:
                pulse = 0.72 + 0.28 * abs(math.sin(t * 5.5))
                r = 4.4 * (pulse if self._mode == 'recording' else 0.85)
                color = RECORD if self._mode != 'flash' else (self._flash_color or RECORD)
                c.create_oval(pulse_x - r - 3, pulse_y - r - 3,
                              pulse_x + r + 3, pulse_y + r + 3,
                              outline=color, width=1)
                c.create_oval(pulse_x - r, pulse_y - r, pulse_x + r, pulse_y + r,
                              fill=color, outline='')

            status_x = pulse_x + 16
            if not compact:
                c.create_text(status_x, pulse_y, text=self._status_label(),
                              fill=FG, font=ui_font(9, 'bold'), anchor='w')
                if self.show_timer and self._mode in ('recording', 'processing'):
                    started = self._record_started or time.monotonic()
                    c.create_text(status_x + 92, pulse_y,
                                  text=format_elapsed(time.monotonic() - started),
                                  fill=FG_DIM, font=ui_font(9), anchor='w')
                if preset['chip']:
                    chip_w, chip_h = 70, 22
                    cx2, cy2 = inner_right, pulse_y
                    _rounded_rect(c, cx2 - chip_w, cy2 - chip_h / 2,
                                  cx2, cy2 + chip_h / 2, chip_h / 2,
                                  fill='#1B2233', outline=BORDER, width=1)
                    c.create_text(cx2 - chip_w / 2, cy2, text='Dictate',
                                  fill=CYAN, font=ui_font(8, 'bold'))

            # Waveform band.
            if compact:
                wave_left = 44
                wave_right = w * 0.42
                wave_cy = h / 2
                wave_h = h * 0.46
            else:
                wave_left = inner_left
                wave_right = inner_right
                wave_cy = 52 if self.size == 'medium' else 70
                wave_h = 28 if self.size == 'medium' else 40

            bars = self._bar_heights
            n = max(1, len(bars))
            band_w = max(1.0, wave_right - wave_left)
            bar_w = band_w / n
            gap = bar_w * 0.38
            half = max(1.15, (bar_w - gap) / 2)
            for i, bh in enumerate(bars):
                cx = wave_left + (i + 0.5) * bar_w
                px_h = max(3.0, bh * wave_h)
                color = lerp_hex(WAVE, WAVE_HOT, min(1.0, bh * 1.15 + level * 0.2))
                if self._mode == 'flash' and self._flash_color:
                    color = lerp_hex(color, self._flash_color, 0.45)
                c.create_rectangle(cx - half, wave_cy - px_h / 2,
                                   cx + half, wave_cy + px_h / 2,
                                   fill=color, outline='')

            transcript = self._visible_transcript()
            if compact:
                c.create_text(wave_right + 12, h / 2, text=transcript or 'Listening…',
                              fill=FG, font=ui_font(10), anchor='w',
                              width=inner_right - (wave_right + 12))
            else:
                ty = h - (22 if self.size == 'medium' else 36)
                c.create_text(inner_left, ty, text=transcript,
                              fill=FG if transcript != 'Listening…' else FG_MUTED,
                              font=ui_font(11 if self.size == 'large' else 10),
                              anchor='w', width=inner_right - inner_left)
                if self.size == 'large' and self._mode == 'recording' and not self._streaming_text:
                    c.create_text(inner_left, ty + 18,
                                  text='Speak naturally — text lands at the cursor.',
                                  fill=FG_MUTED, font=ui_font(8), anchor='w')
        except Exception:
            pass
