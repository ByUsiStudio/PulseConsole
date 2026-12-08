//! 主音量读写。Windows 走 Core Audio（IAudioEndpointVolume），
//! 其它平台提供内存中的模拟实现，仅用于本地联调，不会影响真实系统。

#[cfg(windows)]
mod platform {
    use std::cell::Cell;
    use windows::Win32::Media::Audio::Endpoints::IAudioEndpointVolume;
    use windows::Win32::Media::Audio::{eConsole, eRender, IMMDeviceEnumerator, MMDeviceEnumerator};
    use windows::Win32::System::Com::{
        CoCreateInstance, CoInitializeEx, CLSCTX_ALL, COINIT_MULTITHREADED,
    };

    thread_local! {
        static COM_READY: Cell<bool> = const { Cell::new(false) };
    }

    fn ensure_com() {
        COM_READY.with(|flag| {
            if !flag.get() {
                // 同一线程重复初始化只会返回 S_FALSE，安全
                unsafe {
                    let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
                }
                flag.set(true);
            }
        });
    }

    fn endpoint() -> windows::core::Result<IAudioEndpointVolume> {
        ensure_com();
        unsafe {
            let enumerator: IMMDeviceEnumerator =
                CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
            let device = enumerator.GetDefaultAudioEndpoint(eRender, eConsole)?;
            device.Activate::<IAudioEndpointVolume>(CLSCTX_ALL, None)
        }
    }

    pub fn read() -> Option<(u8, bool)> {
        let iface = endpoint().ok()?;
        unsafe {
            let scalar = iface.GetMasterVolumeLevelScalar().ok()?;
            let muted = iface.GetMute().ok()?.as_bool();
            let level = (scalar * 100.0).round().clamp(0.0, 100.0) as u8;
            Some((level, muted))
        }
    }

    pub fn set_level(level: u8) -> Result<(), String> {
        let level = level.min(100);
        let iface = endpoint().map_err(|e| format!("打开音频设备失败: {e}"))?;
        unsafe {
            iface
                .SetMasterVolumeLevelScalar(level as f32 / 100.0, std::ptr::null())
                .map_err(|e| format!("设置音量失败: {e}"))
        }
    }

    pub fn set_muted(muted: bool) -> Result<(), String> {
        let iface = endpoint().map_err(|e| format!("打开音频设备失败: {e}"))?;
        unsafe {
            iface
                .SetMute(muted, std::ptr::null())
                .map_err(|e| format!("设置静音失败: {e}"))
        }
    }
}

#[cfg(not(windows))]
mod platform {
    use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};

    static LEVEL: AtomicU8 = AtomicU8::new(50);
    static MUTED: AtomicBool = AtomicBool::new(false);

    pub fn read() -> Option<(u8, bool)> {
        Some((LEVEL.load(Ordering::Relaxed), MUTED.load(Ordering::Relaxed)))
    }

    pub fn set_level(level: u8) -> Result<(), String> {
        LEVEL.store(level.min(100), Ordering::Relaxed);
        Ok(())
    }

    pub fn set_muted(muted: bool) -> Result<(), String> {
        MUTED.store(muted, Ordering::Relaxed);
        Ok(())
    }
}

pub fn snapshot() -> crate::api::VolumeState {
    match platform::read() {
        Some((level, muted)) => crate::api::VolumeState {
            level,
            muted,
            available: true,
        },
        None => crate::api::VolumeState {
            level: 0,
            muted: false,
            available: false,
        },
    }
}

pub fn set_level(level: u8) -> Result<(), String> {
    platform::set_level(level)
}

pub fn set_muted(muted: bool) -> Result<(), String> {
    platform::set_muted(muted)
}
