import traceback
from tkinter import messagebox

from desktop import launch

try:
    launch()
except Exception:
    messagebox.showerror("Relay startup failed", traceback.format_exc())
