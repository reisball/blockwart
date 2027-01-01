use super::*;
use std::collections::BTreeSet;

pub fn file(input: &V) -> Result<V> {
    if input["file"].is_object() {
        return Ok(input["file"].clone());
    }
    let body = s(input, "text").trim_start_matches('\u{feff}');
    need(!body.trim().is_empty() && !body.contains('\0'), "format")?;
    let name = s(input, "filename");
    let ext = name.rsplit('.').next().unwrap_or("").to_ascii_lowercase();
    match ext.as_str() {
        "json" => serde_json::from_str(body).map_err(|_| "format"),
        "md" => {
            let title = name.rsplit_once('.').ok_or("format")?.0;
            let slug = title
                .chars()
                .take(88)
                .map(|c| {
                    if c.is_ascii_alphanumeric() || matches!(c, '-' | '_') {
                        c
                    } else {
                        '-'
                    }
                })
                .collect::<String>();
            let heading = body
                .lines()
                .find_map(|x| x.strip_prefix("# "))
                .unwrap_or(title);
            Ok(
                json!({"format":"blockwart/1","items":[{"kind":"document","id":format!("md-{slug}"),"name":heading,"status":"draft","text":body}]}),
            )
        }
        "csv" => {
            let delim = if body.lines().next().unwrap_or_default().contains(';') {
                b';'
            } else {
                b','
            };
            let mut reader = csv::ReaderBuilder::new()
                .delimiter(delim)
                .trim(csv::Trim::All)
                .from_reader(body.as_bytes());
            let keys = reader.headers().map_err(|_| "format")?.clone();
            let set = keys.iter().collect::<BTreeSet<_>>();
            need(
                set.len() == keys.len() && ["id", "kind", "name"].iter().all(|k| set.contains(k)),
                "format",
            )?;
            let mut items = vec![];
            for row in reader.records() {
                let row = row.map_err(|_| "format")?;
                let mut d = json!({"fields":{}});
                for (k, value) in keys.iter().zip(row.iter()) {
                    match k {
                        "tags" => {
                            d[k] = json!(
                                value
                                    .split('|')
                                    .filter(|v| !v.is_empty())
                                    .collect::<Vec<_>>()
                            )
                        }
                        "id" | "kind" | "name" | "status" | "parent" | "text" => {
                            d[k] = json!(value)
                        }
                        _ => {
                            let key = k.strip_prefix("field.").ok_or("format")?;
                            need(good_id(key), "field")?;
                            d["fields"][key] = json!(value);
                        }
                    }
                }
                items.push(d)
            }
            Ok(json!({"format":"blockwart/1","items":items}))
        }
        _ => Err("format"),
    }
}
