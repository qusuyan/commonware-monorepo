#![cfg(feature = "test-traits")]

#[allow(dead_code, unused_imports, unused_macros)]
#[path = "../src/qmdb/benches/common.rs"]
mod common;

use common::{WriteSampler, WriteType, prepare_sampled_writes};
use commonware_utils::TestRng;
use std::collections::{HashMap, HashSet};

#[test]
fn report_within_batch_duplicates_and_between_batch_overlap() {
    const CALLS: u64 = 2_000;
    println!(
        "skew,write_calls,distinct_first,distinct_second,overlap_distinct,second_calls_hitting_first_keys,hottest_first_key_calls"
    );
    for exponent in [0.0, 0.5, 0.8, 1.0, 1.2, 1.5, 2.0] {
        let sampler = WriteSampler::new(4_000_000, exponent).unwrap();
        let mut rng = TestRng::new(99);
        let mut first = Vec::new();
        let mut second = Vec::new();
        prepare_sampled_writes(&mut first, CALLS, &mut rng, WriteType::Overwrite, &sampler);
        prepare_sampled_writes(&mut second, CALLS, &mut rng, WriteType::Overwrite, &sampler);

        let mut frequencies = HashMap::new();
        for &(key, _) in &first {
            *frequencies.entry(key).or_insert(0_u64) += 1;
        }
        let first_keys: HashSet<_> = frequencies.keys().copied().collect();
        let second_keys: HashSet<_> = second.iter().map(|&(key, _)| key).collect();
        let overlap = first_keys.intersection(&second_keys).count();
        let hits = second
            .iter()
            .filter(|(key, _)| first_keys.contains(key))
            .count();
        let hottest = *frequencies.values().max().unwrap();
        println!(
            "{exponent},{CALLS},{},{},{overlap},{hits},{hottest}",
            first_keys.len(),
            second_keys.len()
        );

        assert_eq!(first.len(), CALLS as usize);
        assert_eq!(second.len(), CALLS as usize);
        if exponent == 0.0 {
            assert_eq!(first_keys.len(), 2_000);
        }
        if exponent == 2.0 {
            // Match the archived instrumented workload: fixed calls are not fixed mutations.
            assert_eq!(first_keys.len(), 62);
            assert!(hits > 1_800);
        }
    }
}
