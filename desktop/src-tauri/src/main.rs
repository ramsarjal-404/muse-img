//! The desktop window. All work happens in the Python backend; this program starts it,
//! shows its interface, and starts it again if it ever stops unexpectedly.
//! Pages shown in the window get no access to Tauri commands.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::{
    env, fs,
    io::{Read, Write},
    net::{SocketAddr, TcpStream},
    path::{Path, PathBuf},
    process::{Child, Command, ExitStatus, Stdio},
    thread,
    time::{Duration, Instant},
};

use tauri::{webview::NewWindowResponse, AppHandle, Manager, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_plugin_opener::OpenerExt;

const START_LIMIT: Duration = Duration::from_secs(90);

fn port() -> u16 {
    env::var("MUSE_PORT").ok().and_then(|p| p.parse().ok()).unwrap_or(8765)
}

fn address() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], port()))
}

fn listening() -> bool {
    TcpStream::connect_timeout(&address(), Duration::from_millis(600)).is_ok()
}

/// Something answers on the port; make sure that it is Muse.
fn is_muse() -> bool {
    let Ok(mut s) = TcpStream::connect_timeout(&address(), Duration::from_secs(1)) else { return false };
    let _ = s.set_read_timeout(Some(Duration::from_secs(15)));
    let request = format!("GET /api/ping HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n", port());
    let mut answer = String::new();
    s.write_all(request.as_bytes()).is_ok() && s.read_to_string(&mut answer).is_ok() && answer.contains("\"app\":\"muse\"")
}

fn home() -> PathBuf {
    env::var_os("MUSE_HOME").map(PathBuf::from).unwrap_or_else(|| {
        PathBuf::from(env::var_os("USERPROFILE").or_else(|| env::var_os("HOME")).unwrap_or_default()).join(".muse")
    })
}

/// The packaged backend, or the project's own Python when running from source.
fn backend(app: &AppHandle) -> Option<Command> {
    let name = if cfg!(windows) { "muse-backend.exe" } else { "muse-backend" };
    if let Some(exe) = app.path().resource_dir().ok().map(|d| d.join("backend").join(name)).filter(|p| p.exists()) {
        return Some(Command::new(exe));
    }
    let project = Path::new(env!("CARGO_MANIFEST_DIR")).ancestors().nth(2)?;
    let python = project.join(if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" });
    python.exists().then(|| {
        let mut c = Command::new(python);
        c.args(["-m", "muse"]).current_dir(project);
        c
    })
}

fn start(app: &AppHandle) -> Result<Child, String> {
    let mut c = backend(app).ok_or("Part of Muse is missing. Please install it again.")?;
    let _ = fs::create_dir_all(home());
    let log = fs::File::create(home().join("desktop.log")).map_err(|e| format!("Muse cannot write to {}: {e}", home().display()))?;
    let errors = log.try_clone().map_err(|e| e.to_string())?;
    // The backend watches this process and closes cleanly when the window does.
    c.args(["serve", "--port", &port().to_string(), "--parent-pid", &std::process::id().to_string()]);
    c.stdin(Stdio::null()).stdout(log).stderr(errors);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x0800_0000); // no console window
    }
    #[cfg(target_os = "macos")]
    {
        // Apps opened from the Finder do not get the terminal's PATH, and Homebrew keeps git-lfs there.
        let path = env::var("PATH").unwrap_or_else(|_| "/usr/bin:/bin:/usr/sbin:/sbin".into());
        c.env("PATH", format!("{path}:/opt/homebrew/bin:/usr/local/bin"));
    }
    c.spawn().map_err(|e| format!("Muse could not start: {e}"))
}

fn explain(status: ExitStatus) -> String {
    match status.code() {
        Some(2) => "This library is already open in another copy of Muse.\nClose that one, then open Muse again.".into(),
        Some(3) => format!("Another program is using port {}.\nClose it, then open Muse again.", port()),
        _ => format!("Muse stopped while starting.\nDetails are in {}", home().join("desktop.log").display()),
    }
}

/// Start the backend and wait until it answers.
fn bring_up(app: &AppHandle) -> Result<(), String> {
    let mut child = start(app)?;
    let since = Instant::now();
    loop {
        if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
            // Lost a race with a copy that was already starting? Then use that one.
            return if status.code() == Some(3) && is_muse() { Ok(()) } else { Err(explain(status)) };
        }
        if listening() && is_muse() {
            thread::spawn(move || child.wait()); // collect it when it ends
            return Ok(());
        }
        if since.elapsed() > START_LIMIT {
            let _ = child.kill();
            return Err(format!("Muse is taking too long to start.\nDetails are in {}", home().join("desktop.log").display()));
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn supervise(app: AppHandle, window: WebviewWindow) {
    let interface: Url = format!("http://127.0.0.1:{}/", port()).parse().expect("a valid address");
    let mut starts: Vec<Instant> = Vec::new();
    let mut shown = false;
    loop {
        if !listening() {
            shown = false;
            starts.retain(|t| t.elapsed() < Duration::from_secs(300));
            let result = if starts.len() >= 3 {
                Err(format!("Muse keeps stopping.\nDetails are in {}", home().join("desktop.log").display()))
            } else {
                starts.push(Instant::now());
                bring_up(&app)
            };
            if let Err(why) = result {
                let _ = window.eval(format!("failed({})", serde_json::Value::from(why)));
                return;
            }
        }
        if !shown {
            if !is_muse() {
                let text = serde_json::Value::from(format!("Another program is using port {}.\nClose it, then open Muse again.", port()));
                let _ = window.eval(format!("failed({text})"));
                return;
            }
            let _ = window.navigate(interface.clone());
            shown = true;
        }
        thread::sleep(Duration::from_secs(2));
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            let (inside, outside) = (app.handle().clone(), app.handle().clone());
            let window = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("Muse")
                .inner_size(1380.0, 880.0)
                .min_inner_size(720.0, 520.0)
                .center()
                .disable_drag_drop_handler() // the interface handles dragging itself
                .on_navigation(move |url| {
                    let own = url.scheme() == "tauri" || url.host_str() == Some("tauri.localhost");
                    let muse = url.host_str() == Some("127.0.0.1") && url.port() == Some(port());
                    if !(own || muse || url.scheme() == "about") {
                        open_outside(&inside, url);
                    }
                    own || muse || url.scheme() == "about"
                })
                .on_new_window(move |url, _| {
                    open_outside(&outside, &url);
                    NewWindowResponse::Deny
                })
                .build()?;
            let handle = app.handle().clone();
            thread::spawn(move || supervise(handle, window));
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("the window could not be created");
}

/// Source pages open in the user's own browser, never inside the app.
fn open_outside(app: &AppHandle, url: &Url) {
    if matches!(url.scheme(), "http" | "https") {
        let _ = app.opener().open_url(url.as_str(), None::<&str>);
    }
}
