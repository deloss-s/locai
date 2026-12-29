mod server;

use server::{Server, ServerInfo};
use tauri::{
    Manager, RunEvent, State, TitleBarStyle, WebviewUrl, WebviewWindowBuilder, window::Color,
};

// async: starting the server must not block the window.
#[tauri::command(async)]
fn connect(server: State<'_, Server>) -> Result<ServerInfo, String> {
    server.ensure()
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            let paths = app.path();
            app.manage(Server::new(&paths.resource_dir()?, paths.app_data_dir()?));
            let name = app.config().product_name.clone().unwrap_or_default();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::default())
                .title(name)
                .title_bar_style(TitleBarStyle::Overlay)
                .hidden_title(true)
                .inner_size(1240.0, 800.0)
                .min_inner_size(900.0, 600.0)
                .background_color(Color(33, 33, 33, 255))
                .build()?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![connect])
        .build(tauri::generate_context!())
        .expect("could not build the app")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                app.state::<Server>().stop();
            }
        });
}
