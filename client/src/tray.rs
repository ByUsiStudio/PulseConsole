use std::sync::atomic::Ordering;
use std::sync::Arc;

use crate::config::Config;
use crate::Shared;

#[cfg(windows)]
pub fn run(shared: Arc<Shared>, cfg: Config, version: &str) -> i32 {
    use tray_icon::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
    use tray_icon::{Icon, TrayIconBuilder};
    use windows::Win32::Foundation::HWND;
    use windows::Win32::UI::WindowsAndMessaging::{
        DispatchMessageW, PeekMessageW, TranslateMessage, MSG, PM_REMOVE, WM_QUIT,
    };

    let _ = &cfg;

    let status_item = MenuItem::new("启动中", false, None);
    let toggle_item = MenuItem::new("暂停上报", true, None);
    let quit_item = MenuItem::new("退出", true, None);

    let menu = Menu::new();
    let _ = menu.append(&status_item);
    let _ = menu.append(&PredefinedMenuItem::separator());
    let _ = menu.append(&toggle_item);
    let _ = menu.append(&quit_item);

    let icon = Icon::from_rgba(icon_rgba(32), 32, 32).ok();
    let mut builder = TrayIconBuilder::new()
        .with_menu(Box::new(menu))
        .with_tooltip(format!("Pulse Console 客户端 {version}"));
    if let Some(icon) = icon {
        builder = builder.with_icon(icon);
    }

    let _tray = match builder.build() {
        Ok(tray) => tray,
        Err(err) => {
            eprintln!("托盘创建失败：{err}");
            return 1;
        }
    };

    let quit_id = quit_item.id().clone();
    let toggle_id = toggle_item.id().clone();
    let receiver = MenuEvent::receiver();

    // 所有菜单操作都留在同一线程，避免跨线程句柄问题
    let mut message = MSG::default();
    let mut last_status = String::new();
    let mut last_tick = std::time::Instant::now();

    loop {
        if shared.quit.load(Ordering::Relaxed) {
            break;
        }

        unsafe {
            while PeekMessageW(&mut message, HWND::default(), 0, 0, PM_REMOVE).as_bool() {
                if message.message == WM_QUIT {
                    return 0;
                }
                let _ = TranslateMessage(&message);
                DispatchMessageW(&message);
            }
        }

        while let Ok(event) = receiver.try_recv() {
            if event.id() == &quit_id {
                shared.quit.store(true, Ordering::Relaxed);
                break;
            } else if event.id() == &toggle_id {
                let now_paused = !shared.paused.load(Ordering::Relaxed);
                shared.paused.store(now_paused, Ordering::Relaxed);
                toggle_item.set_text(if now_paused { "继续上报" } else { "暂停上报" });
            }
        }

        if last_tick.elapsed().as_secs() >= 3 {
            last_tick = std::time::Instant::now();
            let line = shared.status_line();
            if line != last_status {
                status_item.set_text(line.clone());
                last_status = line;
            }
        }

        std::thread::sleep(std::time::Duration::from_millis(40));
    }

    0
}

#[cfg(windows)]
fn icon_rgba(size: u32) -> Vec<u8> {
    let mut buffer = vec![0u8; (size * size * 4) as usize];
    let radius = size as f32 * 0.22;
    let bars = [
        (0.30, 0.52, 0.40, 0.74),
        (0.45, 0.32, 0.55, 0.74),
        (0.60, 0.42, 0.70, 0.74),
    ];
    for y in 0..size {
        for x in 0..size {
            let fx = x as f32;
            let fy = y as f32;
            if !rounded_rect(fx, fy, size as f32, radius) {
                continue;
            }
            let index = ((y * size + x) * 4) as usize;
            let mut color = [76u8, 141, 255];
            for (x0, y0, x1, y1) in bars {
                if fx >= x0 * size as f32
                    && fx <= x1 * size as f32
                    && fy >= y0 * size as f32
                    && fy <= y1 * size as f32
                {
                    color = [255, 255, 255];
                }
            }
            buffer[index] = color[0];
            buffer[index + 1] = color[1];
            buffer[index + 2] = color[2];
            buffer[index + 3] = 255;
        }
    }
    buffer
}

#[cfg(windows)]
fn rounded_rect(x: f32, y: f32, size: f32, radius: f32) -> bool {
    let margin = size * 0.06;
    let left = margin;
    let top = margin;
    let right = size - margin;
    let bottom = size - margin;
    if x < left || x > right || y < top || y > bottom {
        return false;
    }
    let cx = x.clamp(left + radius, right - radius);
    let cy = y.clamp(top + radius, bottom - radius);
    let dx = x - cx;
    let dy = y - cy;
    dx * dx + dy * dy <= radius * radius
}

#[cfg(not(windows))]
pub fn run(shared: Arc<Shared>, _cfg: Config, _version: &str) -> i32 {
    // 非 Windows 平台没有托盘实现，退化为前台运行，Ctrl+C 退出
    println!("当前平台不支持托盘，前台运行中，按 Ctrl+C 退出。");
    while !shared.quit.load(Ordering::Relaxed) {
        std::thread::sleep(std::time::Duration::from_secs(5));
        println!("状态：{}", shared.status_line());
    }
    0
}
