//! The local listener is always present. A second listener requires explicit private TLS configuration.
use super::*;
use hyper_util::{rt::TokioIo, service::TowerToHyperService};
use std::{collections::BTreeSet, net::Ipv4Addr, time::Duration};
use tokio_rustls::{
    TlsAcceptor,
    rustls::{
        ServerConfig,
        pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject},
    },
};

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Private {
    address: Ipv4Addr,
    port: u16,
    web: BTreeSet<Ipv4Addr>,
    mcp: BTreeSet<Ipv4Addr>,
    certificate: PathBuf,
    key: PathBuf,
    confirmed: bool,
}
impl Private {
    pub fn load() -> anyhow::Result<Option<Self>> {
        let config = PathBuf::from("Access.json");
        if !config.try_exists()? {
            return Ok(None);
        }
        let p: Self = serde_json::from_slice(&std::fs::read(config)?)?;
        anyhow::ensure!(
            p.confirmed
                && p.address.is_private()
                && p.port >= 1024
                && !(p.web.is_empty() && p.mcp.is_empty())
                && p.web.iter().chain(&p.mcp).all(Ipv4Addr::is_private)
                && p.certificate.is_absolute()
                && p.key.is_absolute(),
            "Private HTTPS requires a confirmed private IPv4 address, explicit clients and absolute certificate paths"
        );
        Ok(Some(p))
    }
    fn authority(&self) -> String {
        format!("{}:{}", self.address, self.port)
    }
    pub fn urls(&self) -> V {
        let base = format!("https://{}", self.authority());
        json!({"web":(!self.web.is_empty()).then(||format!("{base}/")),"mcp":(!self.mcp.is_empty()).then(||format!("{base}/mcp"))})
    }
    pub async fn bind(&self) -> anyhow::Result<(tokio::net::TcpListener, TlsAcceptor)> {
        let chain = CertificateDer::pem_file_iter(&self.certificate)?
            .collect::<std::result::Result<Vec<_>, _>>()?;
        let key = PrivateKeyDer::from_pem_file(&self.key)?;
        let config = ServerConfig::builder_with_provider(Arc::new(
            tokio_rustls::rustls::crypto::aws_lc_rs::default_provider(),
        ))
        .with_safe_default_protocol_versions()?
        .with_no_client_auth()
        .with_single_cert(chain, key)?;
        Ok((
            tokio::net::TcpListener::bind((self.address, self.port)).await?,
            TlsAcceptor::from(Arc::new(config)),
        ))
    }
    pub async fn serve(
        self,
        listener: tokio::net::TcpListener,
        tls: TlsAcceptor,
        router: Router,
    ) -> std::io::Result<()> {
        let permits = Arc::new(tokio::sync::Semaphore::new(128));
        loop {
            let (socket, peer) = listener.accept().await?;
            let std::net::IpAddr::V4(ip) = peer.ip() else {
                continue;
            };
            let web = self.web.contains(&ip);
            let mcp = self.mcp.contains(&ip);
            if !(web || mcp) {
                continue;
            }
            let Ok(ticket) = permits.clone().try_acquire_owned() else {
                continue;
            };
            let acceptor = tls.clone();
            let service = TowerToHyperService::new(guard(
                router.clone(),
                vec![self.authority()],
                true,
                web,
                mcp,
            ));
            tokio::spawn(async move {
                let _ticket = ticket;
                let Ok(Ok(stream)) =
                    tokio::time::timeout(Duration::from_secs(8), acceptor.accept(socket)).await
                else {
                    return;
                };
                let conn = hyper::server::conn::http1::Builder::new()
                    .serve_connection(TokioIo::new(stream), service);
                let _ = tokio::time::timeout(Duration::from_secs(180), conn).await;
            });
        }
    }
}

pub fn guard(router: Router, hosts: Vec<String>, secure: bool, web: bool, mcp: bool) -> Router {
    let scheme = if secure { "https" } else { "http" };
    router.layer(axum::middleware::from_fn(move |mut req:axum::extract::Request,next:axum::middleware::Next| {
        let hosts=hosts.clone();
        async move {
            let headers=req.headers();
            let host=headers.get("host").and_then(|v|v.to_str().ok()).unwrap_or_default();
            if headers.get_all("host").iter().count()!=1 || !hosts.iter().any(|h|h.eq_ignore_ascii_case(host))
              || req.uri().authority().is_some_and(|a|!a.as_str().eq_ignore_ascii_case(host))
              || req.uri().scheme_str().is_some_and(|s|s!=scheme)
              || headers.get_all("origin").iter().count()>1
              || headers.get("origin").is_some_and(|v|!v.to_str().unwrap_or("").eq_ignore_ascii_case(&format!("{scheme}://{host}")))
              || !(if req.uri().path()=="/mcp" {mcp} else {web}) {
                return StatusCode::FORBIDDEN.into_response();
            }
            req.extensions_mut().insert(mcp);
            let mut r=next.run(req).await;
            for (key,value) in [("cache-control","no-store"),("referrer-policy","no-referrer"),("x-content-type-options","nosniff"),
                ("content-security-policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")] {
                r.headers_mut().insert(key,value.parse().unwrap());
            }
            r
        }
    }))
}
