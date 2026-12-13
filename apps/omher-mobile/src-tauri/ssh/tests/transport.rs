use std::{sync::Arc, time::Duration};

use omher_mobile_ssh::{generate_key, public_key, Tunnels};
use russh::keys::{HashAlg, PrivateKey};
use tokio::{io::AsyncReadExt, net::TcpListener, time::timeout};

#[test]
fn ed25519_key_round_trips_through_openssh_encoding() {
    let private = generate_key().unwrap();
    assert!(private.starts_with("-----BEGIN OPENSSH PRIVATE KEY-----"));
    let public = public_key(&private).unwrap();
    assert!(public.starts_with("ssh-ed25519 "));
    assert_ne!(public, public_key(&generate_key().unwrap()).unwrap());
    assert!(public_key("malformed").is_err());
}

#[tokio::test]
async fn disconnect_cancels_in_flight_handshakes_and_allows_another_attempt() {
    timeout(Duration::from_secs(5), async {
        let server = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let port = server.local_addr().unwrap().port();
        let private = generate_key().unwrap();
        let pinned = PrivateKey::from_openssh(&private)
            .unwrap()
            .public_key()
            .fingerprint(HashAlg::Sha256)
            .to_string();
        let tunnels = Arc::new(Tunnels::default());
        let connect = || {
            let tunnels = Arc::clone(&tunnels);
            let private = private.clone();
            let pinned = pinned.clone();
            tokio::spawn(async move {
                tunnels
                    .connect(
                        "server".into(),
                        "127.0.0.1".into(),
                        port,
                        "omher".into(),
                        pinned,
                        private,
                    )
                    .await
            })
        };
        let first = connect();
        let (mut first_socket, _) = server.accept().await.unwrap();
        let second = connect();
        let (mut second_socket, _) = server.accept().await.unwrap();
        assert!(first.await.unwrap().is_err());
        first_socket.read_to_end(&mut Vec::new()).await.unwrap();
        tunnels.disconnect("server").await;
        assert!(second.await.unwrap().is_err());
        second_socket.read_to_end(&mut Vec::new()).await.unwrap();

        let third = connect();
        let (mut third_socket, _) = server.accept().await.unwrap();
        third.abort();
        assert!(third.await.err().unwrap().is_cancelled());
        third_socket.read_to_end(&mut Vec::new()).await.unwrap();
        tunnels.disconnect_all().await;
    })
    .await
    .expect("cancelling SSH handshakes did not settle");
}
