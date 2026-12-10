//! Saved, validated distinct-key traces for controlled reuse experiments.
use crate::common::{
    Digest,
    artifact_io::{self, invalid},
    keys::checksum,
};
use commonware_cryptography::{Hasher as _, Sha256};
use commonware_utils::TestRng;
use rand::{RngExt as _, seq::SliceRandom};
use serde::{Deserialize, Serialize};
use std::{
    cmp::Ordering,
    collections::{BinaryHeap, HashSet},
    fs, io,
    path::Path,
};

pub const ALGORITHM: &str = "exponential-race-log-test-rng-v1";
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Configuration {
    pub schema_version: u32,
    pub algorithm: String,
    pub keys: u64,
    pub updates: usize,
    pub batches: usize,
    pub weight_exponent: f64,
    pub seed: u64,
    pub value_seed: u64,
}
impl Configuration {
    pub fn validate(&self) -> io::Result<()> {
        if self.schema_version != 1
            || self.algorithm != ALGORITHM
            || self.keys == 0
            || self.updates == 0
            || self.updates as u64 > self.keys
            || self.batches == 0
            || !self.weight_exponent.is_finite()
            || self.weight_exponent < 0.0
            || !(self.weight_exponent * (self.keys as f64).ln()).is_finite()
            || self.batches.checked_mul(self.updates).is_none()
        {
            return Err(invalid("invalid trace configuration"));
        }
        Ok(())
    }
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Batch {
    pub batch_index: usize,
    pub key_ids: Vec<u64>,
}
#[derive(Debug)]
pub struct Trace {
    pub config: Configuration,
    pub batches: Vec<Batch>,
    pub checksum: String,
}
#[derive(PartialEq)]
struct Candidate(f64, u64);
impl Eq for Candidate {}
impl Ord for Candidate {
    fn cmp(&self, other: &Self) -> Ordering {
        self.0.total_cmp(&other.0).then(self.1.cmp(&other.1))
    }
}
impl PartialOrd for Candidate {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

pub fn generate(config: Configuration) -> io::Result<Trace> {
    config.validate()?;
    let mut selection = TestRng::new(config.seed);
    let mut ordering = TestRng::new(config.seed ^ 0x6f726465722d7631);
    let mut batches = Vec::new();
    for batch_index in 0..config.batches {
        let mut heap = BinaryHeap::new();
        for id in 0..config.keys {
            // Midpoints of 52-bit bins are strictly between zero and one.
            let u = ((selection.random::<u64>() >> 12) as f64 + 0.5) / 4503599627370496.0;
            let score = (-u.ln()).ln() + config.weight_exponent * ((id + 1) as f64).ln();
            if !score.is_finite() {
                return Err(invalid("nonfinite sampling score"));
            }
            let candidate = Candidate(score, id);
            if heap.len() < config.updates {
                heap.push(candidate);
            } else if candidate < *heap.peek().unwrap() {
                heap.pop();
                heap.push(candidate);
            }
        }
        let mut key_ids: Vec<_> = heap.into_sorted_vec().into_iter().map(|c| c.1).collect();
        key_ids.shuffle(&mut ordering);
        batches.push(Batch {
            batch_index,
            key_ids,
        });
    }
    let trace = Trace {
        config,
        batches,
        checksum: String::new(),
    };
    trace.validate()?;
    Ok(trace)
}
impl Trace {
    pub fn validate(&self) -> io::Result<()> {
        self.config.validate()?;
        if self.batches.len() != self.config.batches {
            return Err(invalid("batch count mismatch"));
        }
        for (index, batch) in self.batches.iter().enumerate() {
            let unique: HashSet<_> = batch.key_ids.iter().collect();
            if batch.batch_index != index
                || batch.key_ids.len() != self.config.updates
                || unique.len() != self.config.updates
                || batch.key_ids.iter().any(|k| *k >= self.config.keys)
            {
                return Err(invalid("invalid batch order, distinct count, or key range"));
            }
        }
        Ok(())
    }
    pub fn save(&self, path: &Path) -> io::Result<()> {
        self.validate()?;
        let _lock = artifact_io::CreationLock::acquire(path)?;
        fs::create_dir(path)?;
        let config = serde_json::to_vec_pretty(&self.config)?;
        let mut batches = Vec::new();
        for batch in &self.batches {
            serde_json::to_writer(&mut batches, batch)?;
            batches.push(b'\n');
        }
        let hashes = format!(
            "{}  configuration.json\n{}  batches.jsonl\n",
            checksum(&config),
            checksum(&batches)
        );
        artifact_io::atomic_write(&path.join("configuration.json"), &config)?;
        artifact_io::atomic_write(&path.join("batches.jsonl"), &batches)?;
        artifact_io::atomic_write(&path.join("checksum.sha256"), hashes.as_bytes())
    }
    pub fn load(path: &Path) -> io::Result<Self> {
        let config = fs::read(path.join("configuration.json"))?;
        let batches = fs::read(path.join("batches.jsonl"))?;
        let hashes = format!(
            "{}  configuration.json\n{}  batches.jsonl\n",
            checksum(&config),
            checksum(&batches)
        );
        if fs::read_to_string(path.join("checksum.sha256"))? != hashes {
            return Err(invalid("trace checksum mismatch"));
        }
        if !batches.ends_with(b"\n") {
            return Err(invalid("truncated batch file"));
        }
        let trace = Self {
            config: serde_json::from_slice(&config)?,
            batches: batches[..batches.len() - 1]
                .split(|b| *b == b'\n')
                .map(serde_json::from_slice)
                .collect::<Result<_, _>>()?,
            checksum: checksum(hashes.as_bytes()),
        };
        trace.validate()?;
        Ok(trace)
    }
    pub fn prepared(&self) -> Vec<Vec<(Digest, Option<Digest>)>> {
        self.batches
            .iter()
            .map(|batch| {
                batch
                    .key_ids
                    .iter()
                    .map(|id| {
                        let key = Sha256::hash(&[&id.to_be_bytes()]);
                        let value = Sha256::hash(&[
                            b"qmdb-reuse-value-v1",
                            &self.config.value_seed.to_be_bytes(),
                            &(batch.batch_index as u64).to_be_bytes(),
                            &id.to_be_bytes(),
                        ]);
                        (key, Some(value))
                    })
                    .collect()
            })
            .collect()
    }
    pub fn overlap(&self, index: usize) -> Option<f64> {
        index.checked_sub(1).map(|previous| {
            let ids: HashSet<_> = self.batches[previous].key_ids.iter().collect();
            self.batches[index]
                .key_ids
                .iter()
                .filter(|id| ids.contains(id))
                .count() as f64
                / self.config.updates as f64
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn heap_matches_full_sort_with_identical_draws() {
        let config = Configuration {
            schema_version: 1,
            algorithm: ALGORITHM.into(),
            keys: 50,
            updates: 7,
            batches: 1,
            weight_exponent: 2.0,
            seed: 99,
            value_seed: 99,
        };
        let trace = generate(config.clone()).unwrap();
        let mut rng = TestRng::new(config.seed);
        let mut scores: Vec<_> = (0..config.keys)
            .map(|id| {
                let u = ((rng.random::<u64>() >> 12) as f64 + 0.5) / 4503599627370496.0;
                Candidate(
                    (-u.ln()).ln() + config.weight_exponent * ((id + 1) as f64).ln(),
                    id,
                )
            })
            .collect();
        scores.sort();
        let expected: HashSet<_> = scores[..config.updates].iter().map(|c| c.1).collect();
        assert_eq!(expected, trace.batches[0].key_ids.iter().copied().collect());
    }
}
