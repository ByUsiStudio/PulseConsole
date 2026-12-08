use serde::Serialize;
use sysinfo::{Disks, System};

#[derive(Serialize, Clone, Debug, Default)]
pub struct Metrics {
    pub cpu: f32,
    pub mem_used: u64,
    pub mem_total: u64,
    pub disk_used: u64,
    pub disk_total: u64,
    pub uptime: u64,
}

/// 只采集硬件/系统层面的聚合指标：CPU、内存、磁盘、运行时长。
/// 不含窗口标题、进程列表、用户操作等任何行为数据。
pub struct Collector {
    sys: System,
}

impl Collector {
    pub fn new() -> Self {
        let mut sys = System::new();
        sys.refresh_memory();
        sys.refresh_cpu_usage();
        Self { sys }
    }

    pub fn sample(&mut self) -> Metrics {
        self.sys.refresh_cpu_usage();
        self.sys.refresh_memory();

        let disks = Disks::new_with_refreshed_list();
        let mut total: u64 = 0;
        let mut available: u64 = 0;
        for disk in disks.list() {
            total = total.saturating_add(disk.total_space());
            available = available.saturating_add(disk.available_space());
        }

        let cpu = self.sys.global_cpu_usage();
        Metrics {
            cpu: (cpu.clamp(0.0, 100.0) * 10.0).round() / 10.0,
            mem_used: self.sys.used_memory(),
            mem_total: self.sys.total_memory(),
            disk_used: total.saturating_sub(available),
            disk_total: total,
            uptime: System::uptime(),
        }
    }
}

impl Default for Collector {
    fn default() -> Self {
        Self::new()
    }
}

pub fn hostname() -> String {
    System::host_name().unwrap_or_else(|| "unknown-host".into())
}

pub fn os_name() -> String {
    System::long_os_version()
        .or_else(|| System::os_version())
        .unwrap_or_else(|| std::env::consts::OS.to_string())
}

pub fn arch() -> String {
    std::env::consts::ARCH.to_string()
}
