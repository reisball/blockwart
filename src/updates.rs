//! Read-only release discovery. Installation requires access to the operating system.
use super::*;

pub const PENDING: &str = ".update-pending";
pub const VERSION: &str = env!("CARGO_PKG_VERSION");
const ASSET: &str = "Blockwart-lokal.zip";
const REPOSITORY: &str = "https://github.com/reisball/blockwart";

fn number(tag: &str) -> Option<[u32; 3]> {
    let v: [u32; 3] = tag
        .split('.')
        .map(|x| x.parse().ok())
        .collect::<Option<Vec<_>>>()?
        .try_into()
        .ok()?;
    (format!("{}.{}.{}", v[0], v[1], v[2]) == tag).then_some(v)
}

fn parse_release(info: &V) -> Result<V> {
    let tag = s(info, "tag_name");
    let available = tag.strip_prefix('v').ok_or("release")?;
    let candidate = number(available).ok_or("release")?;
    let current = number(VERSION).ok_or("release")?;
    let absent = json!({"state":"unavailable","installed":VERSION});
    if candidate < [0, 3, 1]
        || candidate[0] != current[0]
        || info["prerelease"] != false
        || info["draft"] != false
    {
        return Ok(absent);
    }
    let items = info["assets"].as_array().ok_or("release")?;
    let Some(asset) = items.iter().find(|f| f["name"] == ASSET) else {
        return Ok(absent);
    };
    let digest = s(asset, "digest")
        .strip_prefix("sha256:")
        .ok_or("release")?;
    let url = format!("{REPOSITORY}/releases/download/{tag}/{ASSET}");
    need(
        asset["state"] == "uploaded"
            && s(asset, "browser_download_url") == url
            && digest.len() == 64
            && digest.bytes().all(|ch| ch.is_ascii_hexdigit()),
        "release",
    )?;
    Ok(
        json!({"state":if candidate>current {"available"} else {"current"},
        "installed":VERSION,"available":available,"notes":s(info,"body").chars().take(4000).collect::<String>(),
        "link":format!("{REPOSITORY}/releases/tag/{tag}"),"url":url,"sha256":digest}),
    )
}

pub async fn latest() -> Result<V> {
    let response = crate::jobs::client()?
        .get("https://api.github.com/repos/reisball/blockwart/releases/latest")
        .send()
        .await
        .map_err(|_| "network")?;
    need(response.status().is_success(), "network")?;
    parse_release(&crate::jobs::limited(response).await?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn stable_embedded_assets_only() {
        let mut v = json!({"tag_name":"v0.2.0","draft":false,"prerelease":false,"assets":[]});
        assert_eq!(parse_release(&v).unwrap()["state"], "unavailable");
        v["tag_name"] = json!("v0.99.10");
        assert_eq!(parse_release(&v).unwrap()["state"], "unavailable");
        v["assets"] = json!([{"name":ASSET,"digest":format!("sha256:{}","a".repeat(64)),"state":"uploaded","browser_download_url":format!("{REPOSITORY}/releases/download/v0.99.10/{ASSET}")}]);
        assert_eq!(parse_release(&v).unwrap()["state"], "available");
        v["prerelease"] = json!(true);
        assert_eq!(parse_release(&v).unwrap()["state"], "unavailable");
        v["prerelease"] = json!(false);
        v["assets"][0]["digest"] = json!("unknown");
        assert!(parse_release(&v).is_err());
    }
}
