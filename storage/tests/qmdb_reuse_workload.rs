#![cfg(all(feature = "test-traits", feature = "bench-breakdown"))]
#[allow(dead_code, unused_imports, unused_macros)]
#[path = "../src/qmdb/benches/common.rs"]
mod common;
#[allow(dead_code)]
#[path = "../src/qmdb/benches/cpu_workload.rs"]
mod cpu_workload;
#[allow(dead_code)]
#[path = "../src/qmdb/benches/reuse_trace.rs"]
mod reuse_trace;
use common::{Digest, merkleize_config::Descriptor, seed_db};
use commonware_runtime::{Runner as _, Supervisor as _, deterministic};
use commonware_storage::{
    merkle::mmb,
    qmdb::any::traits::{DbAny, MerkleizedBatch},
};
use cpu_workload::{Preparation, Recorder};
use std::{collections::BTreeMap, io};
type AnyUFixBTreeDb<F> = commonware_storage::qmdb::any::unordered::fixed::BTreeDb<
    F,
    deterministic::Context,
    Digest,
    Digest,
    commonware_cryptography::Sha256,
    commonware_storage::translator::EightCap,
    commonware_parallel::Rayon,
>;
type CurOFixDb<F> = commonware_storage::qmdb::current::ordered::fixed::Db<
    F,
    deterministic::Context,
    Digest,
    Digest,
    commonware_cryptography::Sha256,
    commonware_storage::translator::EightCap,
    32,
    commonware_parallel::Rayon,
>;
struct Noop;
impl Recorder for Noop {
    type Window = ();
    type Output = ();
    fn start(&mut self) -> io::Result<()> {
        Ok(())
    }
    fn finish(&mut self, _: ()) -> io::Result<()> {
        Ok(())
    }
}
async fn run<C, P>(
    mut db: C,
    writes: &[Vec<(Digest, Option<Digest>)>],
    evolving: bool,
    prep: &mut P,
) -> Digest
where
    C: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>,
    C::Merkleized: MerkleizedBatch<Digest = Digest>,
    P: Preparation<C>,
{
    let initial = db.root();
    let mut expected = BTreeMap::new();
    for batch in writes {
        let (next, sample) = cpu_workload::replay_batch(db, batch, evolving, &mut Noop, prep)
            .await
            .unwrap();
        db = next;
        if evolving {
            for (k, v) in batch {
                expected.insert(*k, *v);
            }
            assert_eq!(sample.root, db.root());
        } else {
            assert_eq!(initial, db.root());
        }
    }
    // Value reads occur only after the complete measured sequence.
    for (k, v) in expected {
        assert_eq!(db.get(&k).await.unwrap(), v);
    }
    db.root()
}
#[test]
fn replay_matches_reference_and_diagnostic_in_both_variants() {
    deterministic::Runner::default().start(|ctx| async move {
        let trace = reuse_trace::generate(reuse_trace::Configuration {
            schema_version: 1,
            algorithm: reuse_trace::ALGORITHM.into(),
            keys: 32,
            updates: 8,
            batches: 5,
            weight_exponent: 2.0,
            seed: 99,
            value_seed: 99,
        })
        .unwrap();
        let writes = trace.prepared();
        let descriptor = Descriptor::production();
        macro_rules! check {
            ($ty:ident,$cfg:ident,$name:expr) => {{
                let mut roots = Vec::new();
                for (index, evolving) in [(0, true), (1, true), (2, false)] {
                    let child = ctx.child(match index {
                        0 => concat!($name, "_plain"),
                        1 => concat!($name, "_diagnostic"),
                        _ => concat!($name, "_unchanged"),
                    });
                    let mut descriptor = descriptor.clone();
                    descriptor.storage.partition = format!("{}_{}", $name, index);
                    let db = $ty::<mmb::Family>::init(
                        child.child("storage"),
                        descriptor.$cfg(&child, descriptor.cache(&child)),
                    )
                    .await
                    .unwrap();
                    let db = seed_db(db, 32).await;
                    let root = if index == 1 {
                        run(db, &writes, evolving, &mut cpu_workload::Diagnostic).await
                    } else {
                        run(db, &writes, evolving, &mut cpu_workload::Plain).await
                    };
                    roots.push(root);
                }
                assert_eq!(roots[0], roots[1]);
                assert_ne!(roots[0], roots[2]);
            }};
        }
        check!(AnyUFixBTreeDb, any, "any");
        check!(CurOFixDb, current, "current");
    });
}
