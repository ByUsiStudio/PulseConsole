use serde::{Deserialize, Serialize};
use std::time::Duration;

use crate::metrics::Metrics;

#[derive(Serialize, Clone, Debug, Default)]
pub struct VolumeState {
    pub level: u8,
    pub muted: bool,
    pub available: bool,
}

#[derive(Serialize, Clone, Debug)]
pub struct Report {
    pub hostname: String,
    pub os: String,
    pub arch: String,
    pub agent: String,
    pub metrics: Metrics,
    pub volume: VolumeState,
}

#[derive(Deserialize, Debug)]
pub struct EnrollResult {
    pub device_id: String,
    pub device_token: String,
    #[serde(default)]
    pub interval: u64,
}

#[derive(Deserialize, Debug, Clone)]
pub struct Command {
    pub id: i64,
    #[serde(rename = "type")]
    pub kind: String,
    #[serde(default)]
    pub payload: serde_json::Value,
}

#[derive(Deserialize, Debug)]
pub struct ReportResult {
    #[serde(default)]
    pub interval: u64,
    #[serde(default)]
    pub commands: Vec<Command>,
}

#[derive(Deserialize, Default)]
struct ErrorBody {
    #[serde(default)]
    message: String,
}

pub struct Api {
    base: String,
    token: Option<String>,
}

impl Api {
    pub fn new(base: &str, token: Option<&str>) -> Self {
        Self {
            base: base.trim_end_matches('/').to_string(),
            token: token.map(|t| t.to_string()),
        }
    }

    fn post<T: serde::de::DeserializeOwned>(
        &self,
        path: &str,
        body: &impl Serialize,
    ) -> Result<T, String> {
        let url = format!("{}{}", self.base, path);
        let mut request = ureq::post(&url).timeout(Duration::from_secs(10));
        if let Some(token) = &self.token {
            request = request.set("Authorization", &format!("Bearer {token}"));
        }
        match request.send_json(body) {
            Ok(response) => response
                .into_json::<T>()
                .map_err(|e| format!("响应解析失败: {e}")),
            Err(ureq::Error::Status(code, response)) => {
                let message = response
                    .into_json::<ErrorBody>()
                    .ok()
                    .map(|b| b.message)
                    .filter(|m| !m.is_empty())
                    .unwrap_or_else(|| format!("HTTP {code}"));
                Err(message)
            }
            Err(err) => Err(format!("网络错误: {err}")),
        }
    }

    pub fn enrol(
        base: &str,
        enrol_token: &str,
        name: &str,
        hostname: &str,
        os: &str,
        arch: &str,
        agent: &str,
    ) -> Result<EnrollResult, String> {
        let api = Api::new(base, None);
        let body = serde_json::json!({
            "enroll_token": enrol_token,
            "name": name,
            "hostname": hostname,
            "os": os,
            "arch": arch,
            "agent": agent,
        });
        api.post("/api/agent/enroll", &body)
    }

    pub fn report(&self, report: &Report) -> Result<ReportResult, String> {
        self.post("/api/agent/report", report)
    }

    pub fn ack(&self, command_id: i64, ok: bool, message: &str) {
        let body = serde_json::json!({ "id": command_id, "ok": ok, "message": message });
        let _: Result<serde_json::Value, _> = self.post("/api/agent/ack", &body);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::metrics::Metrics;

    fn sample_report() -> Report {
        Report {
            hostname: "PC-01".into(),
            os: "Windows 11".into(),
            arch: "x86_64".into(),
            agent: "0.1.0".into(),
            metrics: Metrics {
                cpu: 12.5,
                mem_used: 1024,
                mem_total: 2048,
                disk_used: 100,
                disk_total: 200,
                uptime: 60,
            },
            volume: VolumeState {
                level: 40,
                muted: false,
                available: true,
            },
        }
    }

    #[test]
    fn report_serializes_flat_metrics() {
        let json = serde_json::to_value(sample_report()).unwrap();
        assert_eq!(json["hostname"], "PC-01");
        assert_eq!(json["metrics"]["cpu"], 12.5);
        assert_eq!(json["volume"]["level"], 40);
        assert_eq!(json["volume"]["available"], true);
        // 不应出现任何窗口/进程字段
        assert!(json.get("windows").is_none());
        assert!(json.get("processes").is_none());
    }

    #[test]
    fn command_deserializes_type_field() {
        let raw = r#"{"id":3,"type":"volume.set","payload":{"level":55}}"#;
        let command: Command = serde_json::from_str(raw).unwrap();
        assert_eq!(command.id, 3);
        assert_eq!(command.kind, "volume.set");
        assert_eq!(command.payload["level"], 55);
    }

    #[test]
    fn report_result_defaults_commands() {
        let result: ReportResult = serde_json::from_str(r#"{"ok":true,"interval":10}"#).unwrap();
        assert_eq!(result.interval, 10);
        assert!(result.commands.is_empty());
    }
}
