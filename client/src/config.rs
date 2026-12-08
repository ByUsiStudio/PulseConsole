use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct Config {
    pub server: String,
    pub device_id: String,
    pub device_token: String,
    pub name: String,
    #[serde(default = "default_interval")]
    pub interval: u64,
}

fn default_interval() -> u64 {
    10
}

impl Config {
    pub fn path() -> PathBuf {
        let base = if cfg!(windows) {
            std::env::var("APPDATA").unwrap_or_else(|_| ".".into())
        } else {
            std::env::var("XDG_CONFIG_HOME")
                .ok()
                .filter(|v| !v.is_empty())
                .or_else(|| std::env::var("HOME").ok().map(|h| format!("{h}/.config")))
                .unwrap_or_else(|| ".".into())
        };
        PathBuf::from(base).join("PulseClient").join("config.json")
    }

    pub fn load() -> Result<Config, String> {
        let path = Self::path();
        let text = fs::read_to_string(&path)
            .map_err(|_| format!("未找到配置文件 {}，请先执行 enroll", path.display()))?;
        serde_json::from_str(&text).map_err(|e| format!("配置文件解析失败: {e}"))
    }

    pub fn save(&self) -> Result<(), String> {
        let path = Self::path();
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent).map_err(|e| format!("创建目录失败: {e}"))?;
        }
        let text = serde_json::to_string_pretty(self).map_err(|e| e.to_string())?;
        fs::write(&path, text).map_err(|e| format!("写入配置失败: {e}"))
    }
}
