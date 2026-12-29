//! Starts the local Python server and stops it with the app.

use std::{
    fs::File,
    io::{self, BufRead, BufReader, Read},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    time::{Duration, Instant},
};

use serde::{Deserialize, Serialize};

#[derive(Clone, Serialize)]
pub struct ServerInfo {
    url: String,
    token: String,
}

#[derive(Deserialize)]
struct Ready {
    port: u16,
}

struct Running {
    child: Child,
    info: ServerInfo,
}

impl Running {
    fn stop(mut self) {
        // Closing stdin asks the server to finish by itself, so it can stop the engines too.
        drop(self.child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(4);
        while Instant::now() < deadline {
            if !matches!(self.child.try_wait(), Ok(None)) {
                return;
            }
            std::thread::sleep(Duration::from_millis(30));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub struct Server {
    data_dir: PathBuf,
    running: Mutex<Option<Running>>,
}

impl Server {
    pub fn new(data_dir: PathBuf) -> Self {
        Self {
            data_dir,
            running: Mutex::new(None),
        }
    }

    /// Returns the running server, or starts a new one when there is none or it has died.
    pub fn ensure(&self) -> Result<ServerInfo, String> {
        let mut running = self.running.lock().map_err(|e| e.to_string())?;
        if let Some(current) = running.as_mut()
            && matches!(current.child.try_wait(), Ok(None))
        {
            return Ok(current.info.clone());
        }
        let started = start(&self.data_dir)?;
        let info = started.info.clone();
        *running = Some(started);
        Ok(info)
    }

    pub fn stop(&self) {
        if let Ok(mut running) = self.running.lock()
            && let Some(current) = running.take()
        {
            current.stop();
        }
    }
}

fn new_token() -> io::Result<String> {
    let mut bytes = [0u8; 32];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

fn start(data_dir: &Path) -> Result<Running, String> {
    // Stage 5 replaces this path with the Python packed inside the app.
    let server_dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../server");
    let python = server_dir.join(".venv/bin/python");
    let token = new_token().map_err(|e| format!("Could not create the server key: {e}"))?;
    let mut child = Command::new(&python)
        .args(["-m", "locai_server", "--data-dir"])
        .arg(data_dir)
        .current_dir(&server_dir)
        .env("LOCAI_TOKEN", &token)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|e| format!("Could not start {}: {e}", python.display()))?;

    let mut line = String::new();
    let stdout = child.stdout.take().ok_or("The server has no output")?;
    let read = BufReader::new(stdout).read_line(&mut line);
    match (read, serde_json::from_str::<Ready>(&line)) {
        (Ok(_), Ok(ready)) => Ok(Running {
            child,
            info: ServerInfo {
                url: format!("http://127.0.0.1:{}", ready.port),
                token,
            },
        }),
        _ => {
            let _ = child.kill();
            let _ = child.wait();
            Err("The local server stopped while starting".into())
        }
    }
}
