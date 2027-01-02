//! A remembered login requires both an explicit, origin-local selector and an
//! HttpOnly cookie. Cookies alone never authorize an API request or MCP.
use super::*;
use axum::http::header::{AUTHORIZATION, COOKIE, ORIGIN};

const TAB_SECONDS: i64 = 8 * 60 * 60;
const REMEMBER_SECONDS: i64 = 30 * 24 * 60 * 60;

fn selector(headers: &HeaderMap) -> Option<&str> {
    // network::guard has already checked the origin against the listener.
    headers.get(ORIGIN)?;
    let value = headers
        .get(AUTHORIZATION)?
        .to_str()
        .ok()?
        .strip_prefix("Browser ")?;
    (value.len() == 24 && value.bytes().all(|b| b.is_ascii_hexdigit())).then_some(value)
}

// Cookies are shared across ports. Keep the explicit origin-local selector
// out of the cookie name as well as its value.
fn cookie_name(key: &str) -> String {
    format!("bw_{}", &hash(key)[..24])
}

fn cookie(headers: &HeaderMap, key: &str, value: &str, age: i64) -> String {
    let secure = if headers[ORIGIN]
        .as_bytes()
        .get(..8)
        .is_some_and(|s| s.eq_ignore_ascii_case(b"https://"))
    {
        "; Secure"
    } else {
        ""
    };
    let name = cookie_name(key);
    format!("{name}={value}; Path=/api/; Max-Age={age}; HttpOnly; SameSite=Strict{secure}")
}

pub fn clear(headers: &HeaderMap) -> Option<String> {
    Some(cookie(headers, selector(headers)?, "", 0))
}

pub fn token(headers: &HeaderMap) -> String {
    if let Some(key) = selector(headers) {
        let expected = cookie_name(key);
        for line in headers.get_all(COOKIE) {
            for pair in line.to_str().unwrap_or_default().split(';') {
                if let Some((name, value)) = pair.trim().split_once('=')
                    && name == expected
                {
                    return format!("{key}.{value}");
                }
            }
        }
    }
    headers
        .get(AUTHORIZATION)
        .and_then(|h| h.to_str().ok())
        .and_then(|s| s.strip_prefix("Bearer "))
        .unwrap_or_default()
        .to_owned()
}

impl Server {
    pub async fn login(
        &mut self,
        v: &V,
        headers: &HeaderMap,
        set_cookie: &mut Option<String>,
    ) -> Result<V> {
        let remember = v["remember"] == true && !self.catalog.users.is_empty();
        if remember {
            need(headers.contains_key(ORIGIN), "forbidden")?;
        }
        let uid = self.enter(v).await?;
        let now = time();
        self.sessions.retain(|_, (_, end)| *end > now);
        let secret = random();
        if remember {
            let key = id();
            self.sessions.insert(
                hash(&format!("{key}.{secret}")),
                (uid, now + REMEMBER_SECONDS),
            );
            *set_cookie = Some(cookie(headers, &key, &secret, REMEMBER_SECONDS));
            Ok(json!({"remembered":key}))
        } else {
            self.sessions
                .insert(hash(&secret), (uid, now + TAB_SECONDS));
            Ok(json!({"session":secret}))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn remembered_login_needs_both_parts_and_origin() {
        let mut headers = HeaderMap::new();
        let key = id();
        let secret = random();
        headers.insert(
            COOKIE,
            format!("other=ignored; {}={secret}", cookie_name(&key))
                .parse()
                .unwrap(),
        );
        assert_eq!(token(&headers), "");
        headers.insert(AUTHORIZATION, format!("Browser {key}").parse().unwrap());
        assert_eq!(token(&headers), "");
        headers.insert(ORIGIN, "https://example.test".parse().unwrap());
        assert_eq!(token(&headers), format!("{key}.{secret}"));
        let issued = cookie(&headers, &key, &secret, REMEMBER_SECONDS);
        assert!(!issued.contains(&key));
        assert!(issued.ends_with("Max-Age=2592000; HttpOnly; SameSite=Strict; Secure"));
        assert!(clear(&headers).unwrap().contains("Max-Age=0;"));
        headers.remove(COOKIE);
        assert_eq!(token(&headers), "");
        headers.insert(AUTHORIZATION, "Bearer independent".parse().unwrap());
        assert_eq!(token(&headers), "independent");
        assert!(clear(&headers).is_none());
    }
}
