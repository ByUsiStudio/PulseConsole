mod api;
mod config;
mod metrics;
mod tray;
mod volume;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const AGENT_VERSION: &str = env!("CARGO_PKG_VERSION");

pub struct Shared {
    pub paused: AtomicBool,
    pub quit: AtomicBool,
    pub last_ok: Mutex<Option<Instant>>,
    pub last_error: Mutex<Option<String>>,
    pub last_action: Mutex<Option<String>>,
}

impl Shared {
    fn new() -> Self {
        Self {
            paused: AtomicBool::new(false),
            quit: AtomicBool::new(false),
            last_ok: Mutex::new(None),
            last_error: Mutex::new(None),
            last_action: Mutex::new(None),
        }
    }

    /// 供托盘显示的一行状态
    pub fn status_line(&self) -> String {
        if self.quit.load(Ordering::Relaxed) {
            return "已停止".into();
        }
        if self.paused.load(Ordering::Relaxed) {
            return "已暂停上报".into();
        }
        if let Some(err) = self.last_error.lock().ok().and_then(|g| g.clone()) {
            return format!("上报失败：{err}");
        }
        if let Some(t) = self.last_ok.lock().ok().and_then(|g| *g) {
            return format!("运行中 · {} 秒前上报", t.elapsed().as_secs());
        }
        "连接中".into()
    }
}

fn log_line(message: &str) {
    use std::io::Write as _;
    let dir = config::Config::path().parent().map(|p| p.to_path_buf());
    if let Some(dir) = dir {
        let _ = std::fs::create_dir_all(&dir);
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(dir.join("client.log"))
        {
            let stamp = match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
                Ok(d) => d.as_secs(),
                Err(_) => 0,
            };
            let _ = writeln!(file, "[{stamp}] {message}");
        }
    }
    #[cfg(debug_assertions)]
    eprintln!("{message}");
}

fn handle_command(api: &api::Api, command: api::Command, shared: &Arc<Shared>) {
    let (ok, message) = match command.kind.as_str() {
        "volume.set" => {
            let level = command
                .payload
                .get("level")
                .and_then(|v| v.as_u64())
                .unwrap_or(0)
                .min(100) as u8;
            match volume::set_level(level) {
                Ok(()) => (true, format!("音量已设为 {level}%")),
                Err(err) => (false, err),
            }
        }
        "volume.mute" => {
            let muted = command
                .payload
                .get("muted")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            match volume::set_muted(muted) {
                Ok(()) => (
                    true,
                    if muted { "已静音".to_string() } else { "已取消静音".to_string() },
                ),
                Err(err) => (false, err),
            }
        }
        other => (false, format!("不支持的指令类型：{other}")),
    };

    log_line(&format!("command {} -> {} ({message})", command.kind, ok));
    if let Ok(mut slot) = shared.last_action.lock() {
        *slot = Some(message.clone());
    }
    api.ack(command.id, ok, &message);
}

fn spawn_worker(cfg: config::Config, shared: Arc<Shared>) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let mut collector = metrics::Collector::new();
        // 第一次 CPU 采样需要间隔，否则读到 0
        thread::sleep(Duration::from_millis(300));
        let _ = collector.sample();

        let api = api::Api::new(&cfg.server, Some(&cfg.device_token));
        let mut interval = cfg.interval.max(3);

        while !shared.quit.load(Ordering::Relaxed) {
            if shared.paused.load(Ordering::Relaxed) {
                thread::sleep(Duration::from_millis(300));
                continue;
            }

            let report = api::Report {
                hostname: metrics::hostname(),
                os: metrics::os_name(),
                arch: metrics::arch(),
                agent: AGENT_VERSION.to_string(),
                metrics: collector.sample(),
                volume: volume::snapshot(),
            };

            match api.report(&report) {
                Ok(result) => {
                    if result.interval >= 3 {
                        interval = result.interval;
                    }
                    if let Ok(mut slot) = shared.last_ok.lock() {
                        *slot = Some(Instant::now());
                    }
                    if let Ok(mut slot) = shared.last_error.lock() {
                        *slot = None;
                    }
                    for command in result.commands {
                        handle_command(&api, command, &shared);
                    }
                }
                Err(err) => {
                    log_line(&format!("report failed: {err}"));
                    if let Ok(mut slot) = shared.last_error.lock() {
                        *slot = Some(err);
                    }
                }
            }

            let deadline = Instant::now() + Duration::from_secs(interval);
            while Instant::now() < deadline && !shared.quit.load(Ordering::Relaxed) {
                thread::sleep(Duration::from_millis(200));
            }
        }
    })
}

fn print_help() {
    println!("pulse-client {AGENT_VERSION}");
    println!();
    println!("用法:");
    println!("  pulse-client enroll --server <地址> --token <注册令牌> [--name <设备名>]");
    println!("  pulse-client run [--headless]");
    println!("  pulse-client status");
    println!();
    println!("示例:");
    println!("  pulse-client enroll --server http://192.168.1.10:25250 --token abc123 --name 办公机");
    println!("  pulse-client run");
}

fn cmd_enroll(args: &[String]) -> i32 {
    let mut server: Option<String> = None;
    let mut token: Option<String> = None;
    let mut name: Option<String> = None;

    let mut index = 0;
    while index < args.len() {
        match args[index].as_str() {
            "--server" => {
                index += 1;
                server = args.get(index).cloned();
            }
            "--token" => {
                index += 1;
                token = args.get(index).cloned();
            }
            "--name" => {
                index += 1;
                name = args.get(index).cloned();
            }
            other => {
                eprintln!("未知参数：{other}");
                return 2;
            }
        }
        index += 1;
    }

    let (Some(server), Some(token)) = (server, token) else {
        eprintln!("缺少 --server 或 --token");
        return 2;
    };

    let hostname = metrics::hostname();
    let device_name = name.unwrap_or_else(|| hostname.clone());

    match api::Api::enrol(
        &server,
        &token,
        &device_name,
        &hostname,
        &metrics::os_name(),
        &metrics::arch(),
        AGENT_VERSION,
    ) {
        Ok(result) => {
            let cfg = config::Config {
                server: server.clone(),
                device_id: result.device_id.clone(),
                device_token: result.device_token,
                name: device_name,
                interval: if result.interval >= 3 { result.interval } else { 10 },
            };
            if let Err(err) = cfg.save() {
                eprintln!("保存配置失败：{err}");
                return 1;
            }
            println!("注册成功");
            println!("  设备 ID : {}", result.device_id);
            println!("  服务端  : {server}");
            println!("  配置文件: {}", config::Config::path().display());
            println!();
            println!("下一步：pulse-client run");
            0
        }
        Err(err) => {
            eprintln!("注册失败：{err}");
            1
        }
    }
}

fn cmd_status() -> i32 {
    match config::Config::load() {
        Ok(cfg) => {
            println!("服务端  : {}", cfg.server);
            println!("设备名  : {}", cfg.name);
            println!("设备 ID : {}", cfg.device_id);
            println!("间隔    : {} 秒", cfg.interval);
            println!("音量    : {:?}", volume::snapshot());
            0
        }
        Err(err) => {
            eprintln!("{err}");
            1
        }
    }
}

fn cmd_run(args: &[String]) -> i32 {
    let headless = args.iter().any(|a| a == "--headless");
    let cfg = match config::Config::load() {
        Ok(cfg) => cfg,
        Err(err) => {
            eprintln!("{err}");
            return 1;
        }
    };

    println!("Pulse Console 客户端 {AGENT_VERSION}");
    println!("服务端：{}   设备：{}", cfg.server, cfg.name);
    log_line(&format!("agent start, server={}", cfg.server));

    let shared = Arc::new(Shared::new());
    let worker = spawn_worker(cfg.clone(), shared.clone());

    let code = if headless {
        while !shared.quit.load(Ordering::Relaxed) {
            thread::sleep(Duration::from_millis(300));
        }
        0
    } else {
        tray::run(shared.clone(), cfg.clone(), AGENT_VERSION)
    };

    shared.quit.store(true, Ordering::Relaxed);
    let _ = worker.join();
    log_line("agent stopped");
    code
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let code = match args.first().map(|s| s.as_str()) {
        Some("enroll") => cmd_enroll(&args[1..]),
        Some("run") => cmd_run(&args[1..]),
        Some("status") => cmd_status(),
        Some("help") | Some("--help") | Some("-h") | None => {
            print_help();
            0
        }
        Some(other) => {
            eprintln!("未知命令：{other}");
            print_help();
            2
        }
    };
    std::process::exit(code);
}
