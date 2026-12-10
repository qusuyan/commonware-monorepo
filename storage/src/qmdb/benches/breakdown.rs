//! Latency breakdown benchmark target for QMDB batch merkleization.
#![allow(dead_code, unused_imports, unused_macros)]
mod common;
mod cpu_workload;
mod reuse_replay;
mod reuse_trace;

use common::{
    AnyUFixBTreeDb, CurOFixDb, Digest, WriteSampler, WriteType,
    merkleize_config::Descriptor,
    parse_write_skew, prepare_sampled_writes,
    snapshots::{self, ReuseMode, Variant},
    stage_prepared_writes,
};
use commonware_runtime::{Runner as _, Supervisor as _, tokio};
use commonware_storage::{
    merkle::mmb,
    qmdb::{
        any::traits::{DbAny, MerkleizedBatch, UnmerkleizedBatch, UnmerkleizedBatchBreakdown},
        breakdown::MerkleizeBreakdown,
    },
};
use commonware_utils::TestRng;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    env,
    fs::{self, OpenOptions},
    hint::black_box,
    io::{self, Write},
    path::PathBuf,
};

const HELP: &str = "qmdb_breakdown --variant any_unordered_btree|current_ordered --keys N --updates N --output DIR [--samples 10] [--write-type overwrite|insert|delete] [--skew 0]\nOutput directory must not exist. QMDB_SNAPSHOT_REUSE defaults to required. APFS CoW snapshot per sample.";

struct Options {
    variant: Variant,
    keys: u64,
    updates: u64,
    samples: u64,
    write_type: WriteType,
    skew: f64,
    output: PathBuf,
    reuse: ReuseMode,
}

fn invalid(message: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message.into())
}

fn parse(args: &[String]) -> io::Result<Options> {
    let mut values = BTreeMap::new();
    let allowed = [
        "--variant",
        "--keys",
        "--updates",
        "--output",
        "--samples",
        "--write-type",
        "--skew",
    ];
    let (pairs, remainder) = args.as_chunks::<2>();
    if !remainder.is_empty() {
        return Err(invalid("each option requires a value"));
    }
    for pair in pairs {
        if !allowed.contains(&pair[0].as_str())
            || pair[1].is_empty()
            || values.insert(pair[0].as_str(), pair[1].as_str()).is_some()
        {
            return Err(invalid(format!("unknown or duplicate option: {}", pair[0])));
        }
    }
    let required = |name| {
        values
            .get(name)
            .copied()
            .ok_or_else(|| invalid(format!("{name} is required")))
    };
    let positive = |value: &str| -> io::Result<u64> {
        value
            .parse::<u64>()
            .ok()
            .filter(|n| *n > 0)
            .ok_or_else(|| invalid("counts must be positive u64 values"))
    };
    let variant = Variant::parse(required("--variant")?)?;
    let keys = positive(required("--keys")?)?;
    let updates = positive(required("--updates")?)?;
    let write_type = match values.get("--write-type").copied().unwrap_or("overwrite") {
        "overwrite" => WriteType::Overwrite,
        "insert" => WriteType::Insert,
        "delete" => WriteType::Delete,
        _ => return Err(invalid("invalid write type for breakdown")),
    };
    Ok(Options {
        variant,
        keys,
        updates,
        write_type,
        samples: positive(values.get("--samples").copied().unwrap_or("10"))?,
        skew: parse_write_skew(values.get("--skew").copied().unwrap_or("0")).map_err(invalid)?,
        output: PathBuf::from(required("--output")?),
        reuse: ReuseMode::parse(env::var("QMDB_SNAPSHOT_REUSE").ok().as_deref())?,
    })
}

fn write_json(path: PathBuf, value: &Value) -> io::Result<()> {
    let mut file = OpenOptions::new().write(true).create_new(true).open(path)?;
    serde_json::to_writer_pretty(&mut file, value)?;
    writeln!(file)
}

fn stats_for(mut values: Vec<f64>) -> Value {
    values.sort_by(f64::total_cmp);
    let n = values.len();
    if n == 0 {
        return json!({"count": 0});
    }
    let sum: f64 = values.iter().sum();
    let mean = sum / n as f64;
    let min = values[0];
    let max = values[n - 1];
    let median = if n.is_multiple_of(2) {
        (values[n / 2 - 1] + values[n / 2]) / 2.0
    } else {
        values[n / 2]
    };
    let p95_idx = ((n as f64 * 0.95).ceil() as usize)
        .saturating_sub(1)
        .min(n - 1);
    let p95 = values[p95_idx];
    let stddev = if n > 1 {
        Some((values.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / (n - 1) as f64).sqrt())
    } else {
        None
    };
    json!({
        "mean": mean,
        "median": median,
        "p95": p95,
        "min": min,
        "max": max,
        "sample_standard_deviation": stddev,
    })
}

async fn run_benchmark<D>(
    db: D,
    manifest: &snapshots::Manifest,
    writes: &[(Digest, Option<Digest>)],
) -> io::Result<(MerkleizeBreakdown, Digest)>
where
    D: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>,
    D::Batch: UnmerkleizedBatchBreakdown<D>,
    D::Merkleized: MerkleizedBatch<Digest = Digest>,
{
    snapshots::check_database(&db, manifest)?;

    let t_total = std::time::Instant::now();
    let mut bd = MerkleizeBreakdown::default();
    let t_stage = std::time::Instant::now();
    let mut batch = db.new_batch();
    for &(k, v) in writes {
        batch = batch.write(k, v);
    }
    bd.stage_writes_ns = t_stage.elapsed().as_nanos() as u64;

    let merkleized = batch
        .merkleize_breakdown(&db, None, &mut bd)
        .await
        .map_err(|e| io::Error::other(format!("{e:?}")))?;

    let t_root = std::time::Instant::now();
    let root = black_box(merkleized.root());
    bd.stage_writes_ns += t_root.elapsed().as_nanos() as u64;
    bd.total_ns = t_total.elapsed().as_nanos() as u64;
    bd.finish();

    drop(db);
    Ok((bd, root))
}

fn run(options: Options) -> io::Result<()> {
    fs::create_dir(&options.output)?;
    let descriptor = Descriptor::production();
    let config = json!({
        "phase": "merkleize",
        "variant": options.variant.name(),
        "keys": options.keys,
        "updates": options.updates,
        "samples": options.samples,
        "write_type": options.write_type.name(),
        "skew": options.skew,
        "rng_seed": 99,
        "snapshot_reuse": options.reuse.name(),
        "tokio_worker_threads": 2,
    });
    write_json(options.output.join("configuration.json"), &config)?;

    let mut ndjson_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(options.output.join("samples.ndjson"))?;

    let sampler = WriteSampler::new(options.keys, options.skew).map_err(invalid)?;
    let mut writes = Vec::new();
    writes
        .try_reserve_exact(options.updates as usize)
        .map_err(io::Error::other)?;
    prepare_sampled_writes(
        &mut writes,
        options.updates,
        &mut TestRng::new(99),
        options.write_type,
        &sampler,
    );

    let mut samples: Vec<MerkleizeBreakdown> = Vec::with_capacity(options.samples as usize);

    for index in 0..options.samples {
        let prepared = snapshots::prepare(options.variant, options.keys, options.reuse)?;
        let provenance = prepared.provenance("qmdb::breakdown");
        let manifest = &prepared.manifest;
        let descriptor = &descriptor;
        let writes = &writes;

        let (bd, root) = tokio::Runner::new(
            tokio::Config::new()
                .with_storage_directory(prepared.scratch.path())
                .with_process_cpu_monitoring(false),
        )
        .start(|ctx| async move {
            let pc = descriptor.cache(&ctx);
            match options.variant {
                Variant::AnyUnorderedBtree => {
                    let db = AnyUFixBTreeDb::<mmb::Family>::init(
                        ctx.child("storage"),
                        descriptor.any(&ctx, pc),
                    )
                    .await
                    .map_err(|e| io::Error::other(format!("{e:?}")))?;
                    run_benchmark(db, manifest, writes).await
                }
                Variant::CurrentOrdered => {
                    let db = CurOFixDb::<mmb::Family>::init(
                        ctx.child("storage"),
                        descriptor.current(&ctx, pc),
                    )
                    .await
                    .map_err(|e| io::Error::other(format!("{e:?}")))?;
                    run_benchmark(db, manifest, writes).await
                }
            }
        })?;

        let sample_record = json!({
            "sample_index": index,
            "provenance": provenance,
            "result_root": format!("{root:?}"),
            "breakdown": bd,
        });
        serde_json::to_writer(&mut ndjson_file, &sample_record)?;
        writeln!(ndjson_file)?;
        ndjson_file.flush()?;

        samples.push(bd);
        drop(prepared);
    }

    // Generate summary statistics
    let n = samples.len() as f64;
    let mean_total = samples.iter().map(|s| s.total_ns as f64).sum::<f64>() / n;

    let stage_names = [
        "stage_writes_ns",
        "index_probe_ns",
        "journal_read_ns",
        "op_gen_ns",
        "diff_sort_await_ns",
        "floor_scan_ns",
        "floor_read_ns",
        "floor_classify_move_ns",
        "ops_tree_merkleize_ns",
        "current_overlay_ns",
        "current_graft_ns",
        "unaccounted_ns",
        "total_ns",
    ];

    let mut stage_stats = serde_json::Map::new();
    for name in stage_names {
        let vals: Vec<f64> = samples
            .iter()
            .map(|s| match name {
                "stage_writes_ns" => s.stage_writes_ns as f64,
                "index_probe_ns" => s.index_probe_ns as f64,
                "journal_read_ns" => s.journal_read_ns as f64,
                "op_gen_ns" => s.op_gen_ns as f64,
                "diff_sort_await_ns" => s.diff_sort_await_ns as f64,
                "floor_scan_ns" => s.floor_scan_ns as f64,
                "floor_read_ns" => s.floor_read_ns as f64,
                "floor_classify_move_ns" => s.floor_classify_move_ns as f64,
                "ops_tree_merkleize_ns" => s.ops_tree_merkleize_ns as f64,
                "current_overlay_ns" => s.current_overlay_ns as f64,
                "current_graft_ns" => s.current_graft_ns as f64,
                "unaccounted_ns" => s.unaccounted_ns as f64,
                "total_ns" => s.total_ns as f64,
                _ => 0.0,
            })
            .collect();
        let mut st = stats_for(vals);
        let m = st["mean"].as_f64().unwrap_or(0.0);
        let pct = if mean_total > 0.0 {
            (m / mean_total) * 100.0
        } else {
            0.0
        };
        st.as_object_mut()
            .unwrap()
            .insert("percent_of_total".into(), json!(pct));
        stage_stats.insert(name.into(), st);
    }

    let counter_names = [
        "existing_locs_read",
        "prev_locs_read",
        "floor_steps_requested",
        "floor_candidates_read",
        "floor_ops_moved",
        "final_ops_len",
        "dirty_chunks_grafted",
    ];

    let mut counter_stats = serde_json::Map::new();
    for name in counter_names {
        let vals: Vec<f64> = samples
            .iter()
            .map(|s| match name {
                "existing_locs_read" => s.existing_locs_read as f64,
                "prev_locs_read" => s.prev_locs_read as f64,
                "floor_steps_requested" => s.floor_steps_requested as f64,
                "floor_candidates_read" => s.floor_candidates_read as f64,
                "floor_ops_moved" => s.floor_ops_moved as f64,
                "final_ops_len" => s.final_ops_len as f64,
                "dirty_chunks_grafted" => s.dirty_chunks_grafted as f64,
                _ => 0.0,
            })
            .collect();
        counter_stats.insert(name.into(), stats_for(vals));
    }

    let summary = json!({
        "configuration": config,
        "sample_count": samples.len(),
        "stages": stage_stats,
        "counters": counter_stats,
    });
    write_json(options.output.join("summary.json"), &summary)?;

    // Write summary.csv
    let mut csv_file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(options.output.join("summary.csv"))?;
    writeln!(
        csv_file,
        "metric,mean,median,p95,min,max,stddev,percent_of_total"
    )?;
    for name in stage_names {
        let st = &summary["stages"][name];
        writeln!(
            csv_file,
            "{},{},{},{},{},{},{},{}",
            name,
            st["mean"],
            st["median"],
            st["p95"],
            st["min"],
            st["max"],
            st["sample_standard_deviation"],
            st["percent_of_total"],
        )?;
    }
    for name in counter_names {
        let st = &summary["counters"][name];
        writeln!(
            csv_file,
            "{},{},{},{},{},{},{},100.0",
            name,
            st["mean"],
            st["median"],
            st["p95"],
            st["min"],
            st["max"],
            st["sample_standard_deviation"],
        )?;
    }

    Ok(())
}

fn main() {
    let mut args = env::args().skip(1).collect::<Vec<_>>();
    if args.last().is_some_and(|arg| arg == "--bench") {
        args.truncate(args.len() - 1);
    }
    if args.is_empty() || args == ["--help"] || args == ["-h"] {
        println!("{HELP}\n{}", reuse_replay::HELP);
        return;
    }
    if let Some(result) = reuse_replay::dispatch(&args, true) {
        if let Err(error) = result {
            eprintln!("{error}\n{}", reuse_replay::HELP);
            std::process::exit(1);
        }
        return;
    }
    if let Err(error) = parse(&args).and_then(run) {
        eprintln!("{error}\n{HELP}");
        std::process::exit(1);
    }
}
