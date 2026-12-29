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
#[serde(rename_all = "lowercase")]
enum Greeting {
    Port(u16),
    Error(String),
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
    /// Holds `locai_server` and its Python.
    home: PathBuf,
    data_dir: PathBuf,
    running: Mutex<Option<Running>>,
}

impl Server {
    pub fn new(resources: &Path, data_dir: PathBuf) -> Self {
        let packed = resources.join("server");
        // `npm run app` uses the server from the repository.
        let home = if cfg!(debug_assertions) && !packed.exists() {
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../server")
        } else {
            packed
        };
        Self {
            home,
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
        let started = start(&self.home, &self.data_dir)?;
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

/// Messages of the server and the engines. The previous file is kept, it may explain a crash.
fn log_file(data_dir: &Path) -> io::Result<File> {
    std::fs::create_dir_all(data_dir)?;
    let path = data_dir.join("server.log");
    let _ = std::fs::rename(&path, data_dir.join("server.old.log"));
    File::create(path)
}

fn start(home: &Path, data_dir: &Path) -> Result<Running, String> {
    let packed = home.join("python/bin/python3");
    let python = if packed.exists() {
        packed
    } else {
        home.join(".venv/bin/python")
    };
    let log = log_file(data_dir).map_or_else(|_| Stdio::null(), Stdio::from);
    let token = new_token().map_err(|e| format!("Could not create the server key: {e}"))?;
    let mut child = Command::new(&python)
        .args(["-m", "locai_server", "--data-dir"])
        .arg(data_dir)
        .current_dir(home)
        .env("LOCAI_TOKEN", &token)
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("PYTHONNOUSERSITE", "1")
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(log)
        .spawn()
        .map_err(|e| format!("Could not start {}: {e}", python.display()))?;

    let mut line = String::new();
    let stdout = child.stdout.take().ok_or("The server has no output")?;
    let read = BufReader::new(stdout).read_line(&mut line);
    match (read, serde_json::from_str::<Greeting>(&line)) {
        (Ok(_), Ok(Greeting::Port(port))) => Ok(Running {
            child,
            info: ServerInfo {
                url: format!("http://127.0.0.1:{port}"),
                token,
            },
        }),
        (_, greeting) => {
            let _ = child.kill();
            let _ = child.wait();
            Err(match greeting {
                Ok(Greeting::Error(reason)) => {
                    format!("The local server could not start: {reason}")
                }
                _ => format!(
                    "The local server stopped while starting. Details: {}",
                    data_dir.join("server.log").display()
                ),
            })
        }
    }
}
