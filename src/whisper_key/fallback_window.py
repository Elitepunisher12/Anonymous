# fallback_window.py
# Safety net for dictation with nowhere to go. When no text field is focused,
# auto-paste would silently drop the transcript — instead it appears here in a
# small window, pre-selected and already on the clipboard, so the user never
# loses what they just said. Runs its own Tk root on a daemon thread.

import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

from .ui_theme import (
    ACCENT_HOVER, BG, BG2, BG3, BORDER, FG, FG_DIM, SUCCESS,
    style_button, ui_font,
)


WIDTH = 520
MIN_HEIGHT = 180
MAX_HEIGHT = 480
PANEL = BG2
TEXT = FG
DIM = FG_DIM


class FallbackWindow:
    def __init__(self):
        self._available = self._check_tk()
        # Guard against stacking: only one fallback window (and its Tk root) is
        # alive at a time. This both avoids a window pile-up on repeated failed
        # deliveries and keeps us to a single transient Tk root coexisting with
        # the always-on level overlay. The transcript is copied to the clipboard
        # by the caller BEFORE show() is called, so skipping a duplicate never
        # loses the text — it's always recoverable with Ctrl+V.
        self._lock = threading.Lock()
        self._open = False

    def _check_tk(self) -> bool:
        try:
            import tkinter  # noqa
            return True
        except ImportError:
            return False

    def show(self, transcript: str, reason: Optional[str] = None):
        if not self._available or not transcript:
            return
        with self._lock:
            if self._open:
                logger.info("Fallback window already open; skipping duplicate "
                            "(transcript is already on the clipboard).")
                return
            self._open = True
        thread = threading.Thread(
            target=self._run_window,
            args=(transcript, reason or "No text field was focused — your dictation is safe here."),
            daemon=True,
            name='fallback-window',
        )
        thread.start()

    # Window body, run on a daemon thread with its own Tk root. The transcript is
    # inserted pre-selected so a single Ctrl+C (or the Copy button) rescues it —
    # this window only ever appears when delivery already had nowhere to go.
    def _run_window(self, transcript: str, reason: str):
        try:
            import tkinter as tk
            import pyperclip

            root = tk.Tk()
            root.title("Whisper Local — Dictation captured")
            root.configure(bg=BG)
            try:
                root.attributes('-topmost', True)
            except Exception:
                pass

            line_count = max(3, min(transcript.count('\n') + 1 + len(transcript) // 60, 18))
            height = min(MAX_HEIGHT, max(MIN_HEIGHT, 110 + line_count * 18))

            try:
                root.update_idletasks()
                sw = root.winfo_screenwidth()
                sh = root.winfo_screenheight()
                x = (sw - WIDTH) // 2
                y = (sh - height) // 2
                root.geometry(f"{WIDTH}x{height}+{x}+{y}")
            except Exception:
                root.geometry(f"{WIDTH}x{height}")

            outer = tk.Frame(root, bg=BG, bd=0, highlightthickness=0)
            outer.pack(fill='both', expand=True, padx=14, pady=12)

            tk.Label(outer, text="Dictation captured",
                     bg=BG, fg=SUCCESS,
                     font=ui_font(12, 'bold'),
                     anchor='w').pack(fill='x')

            tk.Label(outer, text=reason,
                     bg=BG, fg=DIM,
                     font=ui_font(9),
                     anchor='w', wraplength=WIDTH - 30, justify='left').pack(fill='x', pady=(2, 10))

            text_frame = tk.Frame(outer, bg=BORDER, bd=0, highlightthickness=0)
            text_frame.pack(fill='both', expand=True, pady=(0, 10))

            text_widget = tk.Text(
                text_frame, wrap='word', bg=PANEL, fg=TEXT,
                insertbackground=TEXT, bd=0, highlightthickness=0,
                padx=12, pady=10,
                font=ui_font(11),
                relief='flat',
            )
            text_widget.pack(fill='both', expand=True, padx=1, pady=1)
            text_widget.insert('1.0', transcript)
            text_widget.tag_add('sel', '1.0', 'end-1c')

            button_row = tk.Frame(outer, bg=BG)
            button_row.pack(fill='x')

            status_var = tk.StringVar(value="Already on your clipboard — just paste anywhere with Ctrl+V.")
            status = tk.Label(button_row, textvariable=status_var,
                              bg=BG, fg=DIM, font=ui_font(9))
            status.pack(side='left')

            def _copy_again(_=None):
                try:
                    pyperclip.copy(transcript)
                    status_var.set("Copied! Paste anywhere with Ctrl+V.")
                    btn_copy.configure(text="Copied")
                    root.after(1200, lambda: btn_copy.configure(text="Copy"))
                except Exception as e:
                    status_var.set(f"Copy failed: {e}")

            def _dismiss(_=None):
                try:
                    root.destroy()
                except Exception:
                    pass

            btn_close = style_button(
                tk.Button(button_row, text="Close", command=_dismiss,
                          padx=14, pady=6, font=ui_font(9)),
                BG3, TEXT, BORDER, active_fg=TEXT,
            )
            btn_close.pack(side='right', padx=(8, 0))

            btn_copy = style_button(
                tk.Button(button_row, text="Copy", command=_copy_again,
                          padx=16, pady=6, font=ui_font(9, 'bold')),
                SUCCESS, BG, ACCENT_HOVER, active_fg=BG,
            )
            btn_copy.pack(side='right')

            root.bind('<Escape>', _dismiss)
            root.bind('<Control-c>', _copy_again)
            text_widget.focus_set()

            try:
                pyperclip.copy(transcript)
            except Exception:
                pass

            root.mainloop()
        except Exception as e:
            logger.warning(f"Fallback window failed: {e}")
        finally:
            with self._lock:
                self._open = False
