//! Phase boundaries shared by the native runner and boundary tests.

use crate::common::{Digest, stage_prepared_writes};
use commonware_bench::cpu::{Measurement, Sample};
use commonware_storage::{
    merkle::mmb,
    qmdb::any::traits::{DbAny, MerkleizedBatch, UnmerkleizedBatch},
};
use std::{hint::black_box, io};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Merkleize,
    Apply,
}

impl Phase {
    pub const fn name(self) -> &'static str {
        match self {
            Self::Merkleize => "merkleize",
            Self::Apply => "apply",
        }
    }
}

pub trait Recorder {
    type Window;
    type Output;
    fn start(&mut self) -> io::Result<Self::Window>;
    fn finish(&mut self, window: Self::Window) -> io::Result<Self::Output>;
}

pub struct Native;
impl Recorder for Native {
    type Window = Measurement;
    type Output = Sample;
    fn start(&mut self) -> io::Result<Measurement> {
        Measurement::start()
    }
    fn finish(&mut self, window: Measurement) -> io::Result<Sample> {
        window.finish()
    }
}

fn storage_error(error: impl std::fmt::Debug) -> io::Error {
    io::Error::other(format!("{error:?}"))
}

pub async fn measure<C, R>(
    db: C,
    writes: &[(Digest, Option<Digest>)],
    phase: Phase,
    recorder: &mut R,
) -> io::Result<(C, R::Output, Digest)>
where
    C: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>,
    C::Merkleized: MerkleizedBatch<Digest = Digest>,
    R: Recorder,
{
    match phase {
        Phase::Merkleize => {
            let window = recorder.start()?;
            let batch = stage_prepared_writes(db.new_batch(), writes);
            let batch = batch.merkleize(&db, None).await.map_err(storage_error)?;
            let root = black_box(batch.root());
            // Match MerkleizeWorkload::iter(): discard speculative state before returning.
            drop(batch);
            let sample = recorder.finish(window)?;
            Ok((db, sample, root))
        }
        Phase::Apply => {
            let batch = stage_prepared_writes(db.new_batch(), writes);
            let batch = batch.merkleize(&db, None).await.map_err(storage_error)?;
            let expected = batch.root();
            let window = recorder.start()?;
            let (db, _) = db.apply_batch(batch).await.map_err(storage_error)?;
            let sample = recorder.finish(window)?;
            if db.root() != expected {
                return Err(io::Error::other("applied root differs from prepared root"));
            }
            black_box(&db);
            Ok((db, sample, expected))
        }
    }
}

/// Preparation adapter shared by primary and diagnostic replay.
#[cfg(feature = "bench-breakdown")]
pub type Detail = commonware_storage::qmdb::breakdown::MerkleizeBreakdown;
#[cfg(not(feature = "bench-breakdown"))]
pub type Detail = ();

pub trait Preparation<C: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>> {
    async fn prepare(
        &mut self,
        db: &C,
        writes: &[(Digest, Option<Digest>)],
    ) -> io::Result<(C::Merkleized, Option<Detail>)>;
}
pub struct Plain;
impl<C> Preparation<C> for Plain
where
    C: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>,
{
    async fn prepare(
        &mut self,
        db: &C,
        writes: &[(Digest, Option<Digest>)],
    ) -> io::Result<(C::Merkleized, Option<Detail>)> {
        let batch = stage_prepared_writes(db.new_batch(), writes)
            .merkleize(db, None)
            .await
            .map_err(storage_error)?;
        Ok((batch, None))
    }
}
#[cfg(feature = "bench-breakdown")]
pub struct Diagnostic;
#[cfg(feature = "bench-breakdown")]
impl<C> Preparation<C> for Diagnostic
where
    C: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>,
    C::Batch: commonware_storage::qmdb::any::traits::UnmerkleizedBatchBreakdown<C>,
{
    async fn prepare(
        &mut self,
        db: &C,
        writes: &[(Digest, Option<Digest>)],
    ) -> io::Result<(C::Merkleized, Option<Detail>)> {
        use commonware_storage::qmdb::{
            any::traits::UnmerkleizedBatchBreakdown as _, breakdown::MerkleizeBreakdown,
        };
        let total = std::time::Instant::now();
        let stage = std::time::Instant::now();
        let batch = stage_prepared_writes(db.new_batch(), writes);
        let mut bd = MerkleizeBreakdown {
            stage_writes_ns: stage.elapsed().as_nanos() as u64,
            ..Default::default()
        };
        let batch = batch
            .merkleize_breakdown(db, None, &mut bd)
            .await
            .map_err(storage_error)?;
        // Root retrieval and finalization are completed by replay, inside preparation.
        bd.total_ns = total.elapsed().as_nanos() as u64;
        Ok((batch, Some(bd)))
    }
}

pub struct ReplaySample<O> {
    pub preparation: O,
    pub application: Option<O>,
    pub commit: Option<O>,
    pub end_to_end_ns: Option<u64>,
    pub root: Digest,
    pub breakdown: Option<Detail>,
}

/// Replay one batch, retaining the prepared object through application.
pub async fn replay_batch<C, R, P>(
    mut db: C,
    writes: &[(Digest, Option<Digest>)],
    evolving: bool,
    recorder: &mut R,
    preparation: &mut P,
) -> io::Result<(C, ReplaySample<R::Output>)>
where
    C: DbAny<mmb::Family, Key = Digest, Value = Digest, Digest = Digest>,
    C::Merkleized: MerkleizedBatch<Digest = Digest>,
    R: Recorder,
    P: Preparation<C>,
{
    let total = std::time::Instant::now();
    let window = recorder.start()?;
    #[allow(unused_mut)]
    let (batch, mut breakdown) = preparation.prepare(&db, writes).await?;
    #[cfg(feature = "bench-breakdown")]
    let root_started = std::time::Instant::now();
    let root = black_box(batch.root());
    #[cfg(feature = "bench-breakdown")]
    if let Some(bd) = &mut breakdown {
        bd.stage_writes_ns += root_started.elapsed().as_nanos() as u64;
        bd.total_ns = total.elapsed().as_nanos() as u64;
        bd.finish();
    }
    let prep = recorder.finish(window)?;
    let (application, commit, end_to_end_ns) = if evolving {
        let window = recorder.start()?;
        (db, _) = db.apply_batch(batch).await.map_err(storage_error)?;
        let application = recorder.finish(window)?;
        let window = recorder.start()?;
        db = db.commit().await.map_err(storage_error)?;
        let commit = recorder.finish(window)?;
        let elapsed = total.elapsed().as_nanos() as u64;
        if db.root() != root {
            return Err(io::Error::other("replay root mismatch"));
        }
        (Some(application), Some(commit), Some(elapsed))
    } else {
        drop(batch);
        (None, None, None)
    };
    Ok((
        db,
        ReplaySample {
            preparation: prep,
            application,
            commit,
            end_to_end_ns,
            root,
            breakdown,
        },
    ))
}
