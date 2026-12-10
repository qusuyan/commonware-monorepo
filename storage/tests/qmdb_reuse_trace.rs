#![cfg(feature = "test-traits")]
#[allow(dead_code, unused_imports, unused_macros)]
#[path = "../src/qmdb/benches/common.rs"]
mod common;
#[allow(dead_code)]
#[path = "../src/qmdb/benches/reuse_trace.rs"]
mod reuse_trace;
use reuse_trace::*;
fn config(keys: u64, updates: usize, batches: usize, exponent: f64) -> Configuration {
    Configuration {
        schema_version: 1,
        algorithm: ALGORITHM.into(),
        keys,
        updates,
        batches,
        weight_exponent: exponent,
        seed: 99,
        value_seed: 99,
    }
}
#[test]
fn reproducibility_values_and_validation() {
    let trace = generate(config(20, 5, 100, 2.0)).unwrap();
    assert_eq!(
        trace.batches,
        generate(config(20, 5, 100, 2.0)).unwrap().batches
    );
    assert!(trace.overlap(0).is_none());
    let all = generate(config(5, 5, 3, 2.0)).unwrap();
    assert_eq!(all.overlap(1), Some(1.0));
    let writes = all.prepared();
    for (key, value) in &writes[0] {
        assert_ne!(*value, writes[1].iter().find(|(k, _)| k == key).unwrap().1);
    }
    for c in [
        config(0, 1, 1, 0.0),
        config(2, 3, 1, 0.0),
        config(3, 1, 0, 0.0),
        config(3, 1, 1, f64::NAN),
        config(3, 1, 1, -1.0),
    ] {
        assert!(generate(c).is_err());
    }
    let mut bad = generate(config(20, 5, 2, 1.5)).unwrap();
    bad.batches[0].key_ids[1] = bad.batches[0].key_ids[0];
    assert!(bad.validate().is_err());
}
#[test]
fn saved_trace_checks_bytes_and_semantics() {
    let tmp = common::artifact_io::unique(&std::env::temp_dir(), "reuse-test");
    std::fs::create_dir(&tmp).unwrap();
    let path = tmp.join("trace");
    let trace = generate(config(20, 5, 4, 1.5)).unwrap();
    trace.save(&path).unwrap();
    let loaded = Trace::load(&path).unwrap();
    assert_eq!(trace.batches, loaded.batches);
    assert_eq!(trace.prepared(), loaded.prepared());
    assert!(trace.save(&path).is_err());
    std::fs::write(path.join("batches.jsonl"), b"truncated").unwrap();
    assert!(Trace::load(&path).is_err());
    let path = tmp.join("invalid");
    trace.save(&path).unwrap();
    let raw = b"{\"batch_index\":0,\"key_ids\":[0,0,0,0,0]}\n";
    std::fs::write(path.join("batches.jsonl"), raw).unwrap();
    let config = std::fs::read(path.join("configuration.json")).unwrap();
    std::fs::write(
        path.join("checksum.sha256"),
        format!(
            "{}  configuration.json\n{}  batches.jsonl\n",
            common::keys::checksum(&config),
            common::keys::checksum(raw)
        ),
    )
    .unwrap();
    assert!(Trace::load(&path).is_err());
    std::fs::remove_dir_all(tmp).unwrap();
}
#[test]
fn sampling_matches_successive_weighted_reference() {
    // 30K independent batches give a conservative absolute 1% tolerance.
    for exponent in [0.0, 1.5, 2.0] {
        for d in [1, 2] {
            let trace = generate(config(4, d, 30_000, exponent)).unwrap();
            let weights: Vec<_> = (1..=4).map(|r| (r as f64).powf(-exponent)).collect();
            let total: f64 = weights.iter().sum();
            for id in 0..4 {
                let p = weights[id] / total;
                let expected = if d == 1 {
                    p
                } else {
                    p + (0..4)
                        .filter(|j| *j != id)
                        .map(|j| weights[j] / total * weights[id] / (total - weights[j]))
                        .sum::<f64>()
                };
                let observed = trace
                    .batches
                    .iter()
                    .filter(|b| b.key_ids.contains(&(id as u64)))
                    .count() as f64
                    / 30_000.0;
                assert!(
                    (observed - expected).abs() < 0.01,
                    "s={exponent},D={d},id={id}: {observed} vs {expected}"
                );
            }
        }
    }
}
