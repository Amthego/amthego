//! Un seul serveur par base (2026-12-22, red team) : deux vrais processus sur
//! le meme dossier. Le second refuse de demarrer ; une fois le premier arrete,
//! un serveur redemarre. Avant ce verrou, le second demarrait et ses decisions
//! manquaient a la chaine d'audit (jeton delivre, aucun maillon ecrit).

use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

fn free_port() -> u16 {
    std::net::TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

fn server(dir: &std::path::Path) -> std::process::Child {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_amthe_parser"));
    for (k, _) in std::env::vars() {
        if k.starts_with("AMTHE_") {
            cmd.env_remove(k);
        }
    }
    cmd.current_dir(dir)
        .env("AMTHE_PORT", free_port().to_string())
        .env("AMTHE_REST_PORT", free_port().to_string())
        .env("AMTHE_KB_VERIFY", "off")
        .env("AMTHE_ACTION_DEFAULT", "deny")
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap()
}

#[test]
fn a_second_server_on_the_same_database_refuses_to_start() {
    let dir = std::env::temp_dir().join(format!("amthe_two_servers_{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let mut first = server(&dir);
    let lock = dir.join("amthe_adn.db.server.lock");
    let t0 = Instant::now();
    while !lock.exists() && t0.elapsed() < Duration::from_secs(30) {
        std::thread::sleep(Duration::from_millis(50));
    }
    std::thread::sleep(Duration::from_millis(300));
    let mut second = server(&dir);
    let t1 = Instant::now();
    while second.try_wait().unwrap().is_none() && t1.elapsed() < Duration::from_secs(15) {
        std::thread::sleep(Duration::from_millis(50));
    }
    if second.try_wait().unwrap().is_none() {
        second.kill().unwrap();
        first.kill().unwrap();
        panic!("le second serveur a demarre sur la meme base");
    }
    let second = second.wait_with_output().unwrap();
    let err = String::from_utf8_lossy(&second.stderr);
    assert!(!second.status.success());
    assert!(
        err.contains("un autre serveur utilise deja cette base"),
        "{err}"
    );
    assert!(
        first.try_wait().unwrap().is_none(),
        "le premier serveur doit tourner encore"
    );
    first.kill().unwrap();
    first.wait().unwrap();
    // Le verrou suit le processus : apres l'arret, un serveur redemarre.
    let mut again = server(&dir);
    std::thread::sleep(Duration::from_millis(1500));
    assert!(again.try_wait().unwrap().is_none(), "redemarrage refuse");
    again.kill().unwrap();
    again.wait().unwrap();
    let _ = std::fs::remove_dir_all(&dir);
}
