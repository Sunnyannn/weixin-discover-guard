"""Build local matching templates from the signed-in user's own Weixin window."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox
import time

from PIL import Image, ImageTk

import discover_guard as guard

STEPS = (
    "点「发现」两个字的中心。",
    "点「朋友圈」文字的左端，纵向与文字中心齐平。",
    "点菜单列左边界，纵向与「小程序」文字中心齐平。",
    "点菜单列右边界，纵向与「小程序」文字中心齐平。",
)


def create_profile(image, points, exe, dpi, directory=guard.LOCAL):
    (title_x, title_y), (text_left, moments_y), (left, mini_y), (right, _) = points
    pitch = (mini_y - moments_y) / 4
    if not (35 <= pitch <= 140 and 70 <= right - left and left < title_x < right
            and left < text_left < right and 0.45 * pitch <= moments_y - title_y <= 1.65 * pitch):
        raise ValueError("标注位置有误。请重新标注标题中心、朋友圈文字左端和菜单边界。")
    scale = pitch / guard.NORMAL_PITCH
    header_x = title_x - 23 * scale
    row_x = text_left - 4 * scale
    gray = image.convert("L")
    atlas = Image.new("L", (guard.NORMAL_PITCH, 24 * 6))
    for i in range(6):
        x = header_x if i == 0 else row_x
        y = title_y if i == 0 else moments_y + (i - 1) * pitch
        width = 46 if i == 0 else guard.NORMAL_PITCH
        bounds = tuple(round(v) for v in (x, y - 12 * scale, x + width * scale, y + 12 * scale))
        if not (0 <= bounds[0] < bounds[2] <= image.width and 0 <= bounds[1] < bounds[3] <= image.height):
            raise ValueError("标注超出截图范围。请扩大并完整显示菜单。")
        crop = gray.crop(bounds).resize((width, 24), Image.Resampling.LANCZOS)
        if crop.getextrema()[1] - crop.getextrema()[0] < 35:
            raise ValueError("未提取到清晰菜单文字。请完整显示发现页并重新标注。")
        atlas.paste(crop, (0, i * 24))
    profile = {
        "exe": str(exe), "dpi": dpi, "pitch": pitch,
        "title_x": header_x / scale, "row_x": row_x / scale,
        "sidebar_left": left / scale, "sidebar_width": (right - left) / scale,
        "moments_offset": (moments_y - title_y) / scale,
        "capture_height": (mini_y + pitch) / scale,
        "title_width": 46, "patch_height": 24,
    }
    directory.mkdir(parents=True, exist_ok=True)
    atlas.save(directory / "menu-text.png")
    (directory / "profile.json").write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    guard.set_dpi(guard.ct.c_void_p(-4))
    print("在 5 秒内切换到微信「发现」，展开完整菜单。", flush=True)
    time.sleep(5)
    hwnd = guard.get_foreground()
    exe = guard.executable_path(hwnd) if hwnd else None
    bounds = guard.get_bounds(hwnd) if exe and exe.name.lower() in {"weixin.exe", "wechat.exe"} else None
    if not bounds:
        raise SystemExit("前台窗口不是 Windows 微信。请重新运行校准命令。")
    left, top, right, bottom = bounds
    dpi = guard.get_window_dpi(hwnd) or 96
    visual_scale = max(dpi / 96, 1.0)
    image = guard.capture_region(left, top, min(right - left, round(510 * visual_scale)),
                                 min(bottom - top, round(690 * visual_scale)))
    preview = image.copy()
    preview.thumbnail((760, 650))
    width, height = preview.size
    root = tk.Tk()
    root.title("微信发现页拦截 · 本地校准")
    status = tk.StringVar(value=STEPS[0])
    tk.Label(root, textvariable=status, padx=12, pady=12).pack()
    canvas = tk.Canvas(root, width=width, height=height, highlightthickness=0)
    canvas.pack()
    photo = ImageTk.PhotoImage(preview)
    canvas.create_image(0, 0, image=photo, anchor="nw")
    points = []

    def select(event):
        points.append((event.x * image.width / width, event.y * image.height / height))
        if len(points) < len(STEPS):
            status.set(STEPS[len(points)])
            return
        try:
            create_profile(image, points, exe, dpi)
        except ValueError as err:
            messagebox.showerror("校准失败", str(err))
            points.clear()
            status.set(STEPS[0])
            return
        print("本地模板已保存。")
        root.destroy()

    canvas.bind("<Button-1>", select)
    root.mainloop()
    if len(points) != len(STEPS):
        raise SystemExit("校准已取消。")


if __name__ == "__main__":
    main()
