#![cfg(all(feature = "test-traits", feature = "bench-breakdown"))]

#[allow(dead_code, unused_imports, unused_macros)]
#[path = "../src/qmdb/benches/common.rs"]
mod common;

use common::{Digest, any_fix_cfg, cur_fix_cfg, make_fixed_value, seed_db};
use commonware_cryptography::{Hasher as _, Sha256};
use commonware_parallel::Rayon;
use commonware_runtime::{Runner as _, Supervisor as _, deterministic};
use commonware_storage::{
    merkle::mmb,
    qmdb::{
        any::traits::MerkleizedBatch,
        breakdown::MerkleizeBreakdown,
    },
};
use commonware_utils::TestRng;

type AnyBTreeDb = commonware_storage::qmdb::any::unordered::fixed::BTreeDb<
    mmb::Family,
    deterministic::Context,
    Digest,
    Digest,
    Sha256,
    commonware_storage::translator::EightCap,
    Rayon,
>;

type CurOrderedDb = commonware_storage::qmdb::current::ordered::fixed::Db<
    mmb::Family,
    deterministic::Context,
    Digest,
    Digest,
    Sha256,
    commonware_storage::translator::EightCap,
    32,
    Rayon,
>;

#[test]
fn test_breakdown_any_insert_vs_overwrite() {
    deterministic::Runner::default().start(|ctx| async move {
        let any_cfg = any_fix_cfg(&ctx);
        let db = AnyBTreeDb::init(ctx.child("storage_any"), any_cfg).await.unwrap();
        let db = seed_db(db, 1000).await;

        let mut rng = TestRng::new(1234);

        // 1. Pure Overwrite (keys 0..100)
        let mut overwrite_writes = Vec::new();
        for i in 0u64..100 {
            let key = Sha256::hash(&[&i.to_be_bytes()]);
            overwrite_writes.push((key, Some(make_fixed_value(&mut rng))));
        }

        let mut bd_ow = MerkleizeBreakdown::default();
        let t0 = std::time::Instant::now();
        let t_stage = std::time::Instant::now();
        let mut batch = db.new_batch();
        for (k, v) in overwrite_writes {
            batch = batch.write(k, v);
        }
        bd_ow.stage_writes_ns = t_stage.elapsed().as_nanos() as u64;
        let merkleized = batch.merkleize_breakdown(&db, None, &mut bd_ow).await.unwrap();
        let t_root = std::time::Instant::now();
        let _ = merkleized.root();
        bd_ow.stage_writes_ns += t_root.elapsed().as_nanos() as u64;
        bd_ow.total_ns = t0.elapsed().as_nanos() as u64;
        bd_ow.finish();

        // Overwrite assertions:
        assert_eq!(bd_ow.existing_locs_read, 100, "all 100 existing keys should be resolved");
        assert_eq!(bd_ow.prev_locs_read, 0, "any unordered does not read prev locs");
        assert_eq!(bd_ow.floor_steps_requested, 101, "user_steps + 1 on overwrite");
        assert_eq!(bd_ow.dirty_chunks_grafted, 0, "no grafting in any");
        assert!(bd_ow.accounted_ns() <= bd_ow.total_ns);
        assert!(bd_ow.total_ns > 0);

        // 2. Pure Insert (fresh keys 1000..1100)
        let mut insert_writes = Vec::new();
        for i in 1000u64..1100 {
            let key = Sha256::hash(&[&i.to_be_bytes()]);
            insert_writes.push((key, Some(make_fixed_value(&mut rng))));
        }

        let mut bd_in = MerkleizeBreakdown::default();
        let t0 = std::time::Instant::now();
        let t_stage = std::time::Instant::now();
        let mut batch = db.new_batch();
        for (k, v) in insert_writes {
            batch = batch.write(k, v);
        }
        bd_in.stage_writes_ns = t_stage.elapsed().as_nanos() as u64;
        let merkleized = batch.merkleize_breakdown(&db, None, &mut bd_in).await.unwrap();
        let t_root = std::time::Instant::now();
        let _ = merkleized.root();
        bd_in.stage_writes_ns += t_root.elapsed().as_nanos() as u64;
        bd_in.total_ns = t0.elapsed().as_nanos() as u64;
        bd_in.finish();

        // Insert assertions:
        assert_eq!(bd_in.existing_locs_read, 0, "fresh insert keys do not exist in snapshot");
        assert_eq!(bd_in.prev_locs_read, 0, "any unordered does not read prev locs");
        assert_eq!(bd_in.floor_steps_requested, 1, "floor raise bypassed: user_steps == 0");
        assert_eq!(bd_in.dirty_chunks_grafted, 0, "no grafting in any");
        assert!(bd_in.accounted_ns() <= bd_in.total_ns);
        assert!(bd_in.total_ns > 0);

        // 3. Diagnostic attribution check: QMDB_BREAKDOWN_CHARGE_CREATE_STEPS=1
        unsafe { std::env::set_var("QMDB_BREAKDOWN_CHARGE_CREATE_STEPS", "1") };
        let mut bd_charged = MerkleizeBreakdown::default();
        let mut insert_writes2 = Vec::new();
        for i in 2000u64..2100 {
            let key = Sha256::hash(&[&i.to_be_bytes()]);
            insert_writes2.push((key, Some(make_fixed_value(&mut rng))));
        }
        let mut batch = db.new_batch();
        for (k, v) in insert_writes2 {
            batch = batch.write(k, v);
        }
        let _ = batch.merkleize_breakdown(&db, None, &mut bd_charged).await.unwrap();
        unsafe { std::env::remove_var("QMDB_BREAKDOWN_CHARGE_CREATE_STEPS") };

        assert_eq!(bd_charged.existing_locs_read, 0, "still fresh keys");
        assert_eq!(bd_charged.floor_steps_requested, 101, "charged create steps should request 101 floor steps");

        db.destroy().await.unwrap();
    });
}

#[test]
fn test_breakdown_current_ordered_insert() {
    deterministic::Runner::default().start(|ctx| async move {
        let cur_cfg = cur_fix_cfg(&ctx);
        let db = CurOrderedDb::init(ctx.child("storage_cur"), cur_cfg).await.unwrap();
        let db = seed_db(db, 1000).await;

        let mut rng = TestRng::new(5678);

        // Pure Insert into current::ordered (keys 1000..1100)
        let mut insert_writes = Vec::new();
        for i in 1000u64..1100 {
            let key = Sha256::hash(&[&i.to_be_bytes()]);
            insert_writes.push((key, Some(make_fixed_value(&mut rng))));
        }

        let mut bd = MerkleizeBreakdown::default();
        let t0 = std::time::Instant::now();
        let t_stage = std::time::Instant::now();
        let mut batch = db.new_batch();
        for (k, v) in insert_writes {
            batch = batch.write(k, v);
        }
        bd.stage_writes_ns = t_stage.elapsed().as_nanos() as u64;
        let merkleized = batch.merkleize_breakdown(&db, None, &mut bd).await.unwrap();
        let t_root = std::time::Instant::now();
        let _ = merkleized.root();
        bd.stage_writes_ns += t_root.elapsed().as_nanos() as u64;
        bd.total_ns = t0.elapsed().as_nanos() as u64;
        bd.finish();

        // Current Ordered Insert assertions:
        assert_eq!(bd.existing_locs_read, 0, "insert keys do not exist in snapshot");
        assert!(bd.prev_locs_read > 0, "ordered insert must read predecessor locations");
        assert!(bd.floor_steps_requested > 1, "predecessor rewrites increment user_steps");
        assert!(bd.floor_steps_requested <= 101, "at most 100 predecessor rewrites + 1 commit floor");
        assert!(bd.dirty_chunks_grafted > 0, "current layer must graft modified chunks");
        assert!(bd.accounted_ns() <= bd.total_ns);
        assert!(bd.total_ns > 0);

        db.destroy().await.unwrap();
    });
}
