# ui_theme.py
# Shared Fluid Voice / Wispr Flow palette and Tk helpers. Overlay, settings,
# history, fallback, welcome, and cheat-sheet windows import from here so a
# visual redesign is one file instead of five copies of hex codes.

import sys

# Prefer the platform's UI font; Tk silently falls back if a face is missing.
if sys.platform == 'win32':
    FONT_UI = 'Segoe UI'
elif sys.platform == 'darwin':
    FONT_UI = 'Helvetica Neue'
else:
    FONT_UI = 'Helvetica'

# Surfaces — deep navy, not GitHub-dark. Reads as a native dictation HUD.
BG = '#0B0E14'
BG2 = '#121722'
BG3 = '#1A2230'
BG_PILL = '#10151F'
BORDER = '#2A3344'
SEP = '#243044'

# Text
FG = '#F1F5F9'
FG_DIM = '#94A3B8'
FG_MUTED = '#64748B'

# Accents — indigo / cyan, closer to Fluid Voice than GitHub blue.
ACCENT = '#7C8CFF'
ACCENT_HOVER = '#9AA6FF'
ACCENT_SOFT = '#A5B4FC'
CYAN = '#67E8F9'
WAVE = '#8B9CFF'
WAVE_HOT = '#C4B5FD'

# Status
RECORD = '#FB7185'
SUCCESS = '#34D399'
SUCCESS_HOVER = '#6EE7B7'
ERROR = '#FB7185'

# Windows chroma-key used to punch rounded corners out of the overlay HWND.
TRANSPARENT_KEY = '#FF00FF'


def ui_font(size: int, weight: str = 'normal'):
    # Tk accepts 'bold' reliably across platforms; 'semibold' does not.
    return (FONT_UI, size, weight)


def apply_ttk_style(root):
    # Dark notebook / combobox so Settings doesn't flash native light widgets.
    try:
        from tkinter import ttk
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', background=BG, foreground=FG, borderwidth=0)
        style.configure('TNotebook', background=BG, borderwidth=0)
        style.configure('TNotebook.Tab', background=BG3, foreground=FG_DIM,
                        padding=[14, 7], font=ui_font(9))
        style.map('TNotebook.Tab',
                  background=[('selected', BG2)],
                  foreground=[('selected', FG)])
        style.configure('TFrame', background=BG)
        style.configure('TLabel', background=BG, foreground=FG)
        style.configure('TCheckbutton', background=BG, foreground=FG)
        style.configure('TEntry', fieldbackground=BG2, foreground=FG,
                        insertcolor=FG, bordercolor=SEP)
        style.configure('TCombobox', fieldbackground=BG2, foreground=FG,
                        selectbackground=BG2, selectforeground=FG)
        style.configure('TSeparator', background=SEP)
    except Exception:
        pass


def style_button(btn, bg, fg, hover_bg, active_fg=None):
    # Flat pill buttons with a hover wash — Tk has no CSS, so we bind it.
    kwargs = {
        'bg': bg, 'fg': fg, 'activebackground': hover_bg,
        'relief': 'flat', 'bd': 0, 'cursor': 'hand2',
        'highlightthickness': 0,
    }
    if active_fg is not None:
        kwargs['activeforeground'] = active_fg
    btn.configure(**kwargs)
    btn.bind('<Enter>', lambda _e: btn.configure(bg=hover_bg), add='+')
    btn.bind('<Leave>', lambda _e: btn.configure(bg=bg), add='+')
    return btn
