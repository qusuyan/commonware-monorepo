//! CLI and snapshot lifecycle for saved-trace replay in both existing runners.
use crate::{
    common::{
        AnyUFixBTreeDb, CurOFixDb,
        artifact_io::invalid,
        merkleize_config::Descriptor,
        snapshots::{self, ReuseMode, Variant},
    },
    cpu_workload::{self, Native},
    reuse_trace::{self, Configuration, Trace},
};
use commonware_bench::cpu::{Measurement, Sample};
use commonware_runtime::{Runner as _, Supervisor as _, tokio};
use commonware_storage::{merkle::mmb, qmdb::any::traits::DbAny as _};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    env,
    fs::{self, OpenOptions},
    io::{self, Write},
    path::Path,
    time::Instant,
};

pub const HELP: &str = "Saved traces: generate-trace --keys N --updates D --batches B --weight-exponent S --seed N --output DIR\nReplay: replay --trace DIR --variant any_unordered_btree|current_ordered --mode evolving|unchanged --output DIR";
fn write_json(path: &Path, value: &Value) -> io::Result<()> {
    let mut file = OpenOptions::new().write(true).create_new(true).open(path)?;
    serde_json::to_writer_pretty(&mut file, value)?;
    writeln!(file)
}
fn phase(sample: Option<Sample>, empty: Sample, updates: usize) -> io::Result<Value> {
    let Some(sample) = sample else {
        return Ok(Value::Null);
    };
    let normalized = sample.normalize(1, updates as u64)?;
    let warning = if normalized.total_cpu_ns == 0 {
        Some("below_accounting_resolution")
    } else if normalized.total_cpu_ns
        <= (empty.user_cpu_ns + empty.system_cpu_ns).saturating_mul(10)
    {
        Some("within_10x_empty_window")
    } else {
        None
    };
    Ok(json!({"sample":sample,"normalized":normalized,"precision_warning":warning}))
}

/// Return None for legacy invocation, preserving its parser and output format.
pub fn dispatch(args: &[String], diagnostic: bool) -> Option<io::Result<()>> {
    match args.first().map(String::as_str) {
        Some("generate-trace" | "replay") => Some(run(args, diagnostic)),
        _ => None,
    }
}
fn run(args: &[String], diagnostic: bool) -> io::Result<()> {
    let generation = args[0] == "generate-trace";
    let allowed: &[&str] = if generation {
        &[
            "--keys",
            "--updates",
            "--batches",
            "--weight-exponent",
            "--seed",
            "--output",
        ]
    } else {
        &["--trace", "--variant", "--mode", "--output"]
    };
    let mut options = BTreeMap::new();
    let (pairs, tail) = args[1..].as_chunks::<2>();
    if !tail.is_empty() {
        return Err(invalid("each option requires a value"));
    }
    for pair in pairs {
        if !allowed.contains(&pair[0].as_str())
            || options.insert(pair[0].as_str(), pair[1].as_str()).is_some()
        {
            return Err(invalid("unknown or duplicate option"));
        }
    }
    let required = |key| {
        options
            .get(key)
            .copied()
            .ok_or_else(|| invalid(format!("{key} is required")))
    };
    let output = Path::new(required("--output")?);
    if output.try_exists()? {
        return Err(invalid("output already exists"));
    }
    if generation {
        let number = |key| {
            required(key)?
                .parse::<u64>()
                .map_err(|_| invalid("invalid integer"))
        };
        let started = Instant::now();
        let trace = reuse_trace::generate(Configuration {
            schema_version: 1,
            algorithm: reuse_trace::ALGORITHM.into(),
            keys: number("--keys")?,
            updates: usize::try_from(number("--updates")?).map_err(|e| invalid(format!("{e}")))?,
            batches: usize::try_from(number("--batches")?).map_err(|e| invalid(format!("{e}")))?,
            weight_exponent: required("--weight-exponent")?
                .parse()
                .map_err(|e| invalid(format!("{e}")))?,
            seed: number("--seed")?,
            value_seed: number("--seed")?,
        })?;
        trace.save(output)?;
        println!(
            "trace generated and saved in {:.3}s",
            started.elapsed().as_secs_f64()
        );
        return Ok(());
    }
    let trace_path = Path::new(required("--trace")?);
    let trace = Trace::load(trace_path)?;
    let variant = Variant::parse(required("--variant")?)?;
    let evolving = match required("--mode")? {
        "evolving" => true,
        "unchanged" => false,
        _ => return Err(invalid("invalid lifecycle mode")),
    };
    Measurement::start()?.finish()?;
    fs::create_dir(output)?;
    let setup = Instant::now();
    let writes = trace.prepared();
    let reuse = ReuseMode::parse(env::var("QMDB_SNAPSHOT_REUSE").ok().as_deref())?;
    let prepared = snapshots::prepare(variant, trace.config.keys, reuse)?;
    let provenance = prepared.provenance("qmdb::skew_reuse");
    let descriptor = Descriptor::production();
    let config = json!({"schema_version":1,"boundary_version":"reuse-phases-v1","pass":if diagnostic {"diagnostic"} else {"primary"},"variant":variant.name(),"trace":trace.config,"trace_checksum":trace.checksum,"trace_path":fs::canonicalize(trace_path)?,"mode":if evolving {"evolving"} else {"unchanged"},"descriptor":descriptor,"provenance":provenance,"command":env::args().collect::<Vec<_>>(),"commonware_page_cache":"retained_after_open","os_page_cache":"not_cleared","commit_policy":"commit_each_batch_no_sync","counter_scope":"current_process_all_threads_excluding_children","outer_interval":"before_preparation_counter_start_through_commit_counter_finish","tokio_worker_threads":2,"overhead_subtracted":false});
    write_json(&output.join("configuration.json"), &config)?;
    let setup_ns = setup.elapsed().as_nanos();
    let manifest = &prepared.manifest;
    let rows = tokio::Runner::new(tokio::Config::new().with_storage_directory(prepared.scratch.path()).with_process_cpu_monitoring(false)).start(|ctx| async move {
        let pc = descriptor.cache(&ctx);
        macro_rules! replay {
            ($init:expr) => {{
                let mut db = $init.map_err(|e| io::Error::other(format!("{e:?}")))?;
                snapshots::check_database(&db, manifest)?;
                let empty = Measurement::start()?.finish()?;
                let mut rows = Vec::new();
                for (index, batch) in writes.iter().enumerate() {
                    let result;
                    #[cfg(feature = "bench-breakdown")]
                    { result = if diagnostic { cpu_workload::replay_batch(db, batch, evolving, &mut Native, &mut cpu_workload::Diagnostic).await? } else { cpu_workload::replay_batch(db, batch, evolving, &mut Native, &mut cpu_workload::Plain).await? }; }
                    #[cfg(not(feature = "bench-breakdown"))]
                    { if diagnostic { return Err(invalid("diagnostic requires bench-breakdown")); }
                      result = cpu_workload::replay_batch(db, batch, evolving, &mut Native, &mut cpu_workload::Plain).await?; }
                    let (next, sample) = result; db = next;
                    rows.push(json!({"batch_index":index,"distinct_updates":batch.len(),"overlap":trace.overlap(index),"end_to_end_ns":sample.end_to_end_ns,"preparation":phase(Some(sample.preparation),empty,batch.len())?,"application":phase(sample.application,empty,batch.len())?,"commit":phase(sample.commit,empty,batch.len())?,"breakdown":sample.breakdown,"root":format!("{:?}",sample.root),"bounds":format!("{:?}",db.bounds()),"empty_window":empty}));
                }
                if evolving {
                    let mut expected = BTreeMap::new();
                    for batch in &writes { for (key, value) in batch { expected.insert(*key, *value); } }
                    for (key, value) in expected {
                        if db.get(&key).await.map_err(|e| io::Error::other(format!("{e:?}")))? != value { return Err(invalid("post-replay value mismatch")); }
                    }
                }
                Ok::<_,io::Error>(rows)
            }};
        }
        match variant {
            Variant::AnyUnorderedBtree => replay!(AnyUFixBTreeDb::<mmb::Family>::init(ctx.child("storage"), descriptor.any(&ctx,pc)).await),
            Variant::CurrentOrdered => replay!(CurOFixDb::<mmb::Family>::init(ctx.child("storage"), descriptor.current(&ctx,pc)).await),
        }
    })?;
    let mut raw = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(output.join("samples.jsonl"))?;
    for row in &rows {
        serde_json::to_writer(&mut raw, row)?;
        writeln!(raw)?;
    }
    raw.sync_all()?;
    write_json(
        &output.join("summary.json"),
        &json!({"complete":true,"batch_count":rows.len(),"setup_before_open_ns":setup_ns,"configuration":config,"mean_end_to_end_ns":if evolving {Some(rows.iter().map(|r| r["end_to_end_ns"].as_f64().unwrap()).sum::<f64>()/rows.len() as f64)} else {None},"final_root":rows.last().unwrap()["root"],"variability_unit":"process_run; batches are dependent"}),
    )
}
