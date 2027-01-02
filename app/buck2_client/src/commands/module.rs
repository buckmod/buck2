/*
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is dual-licensed under either the MIT license found in the
 * LICENSE-MIT file in the root directory of this source tree or the Apache
 * License, Version 2.0 found in the LICENSE-APACHE file in the root directory
 * of this source tree. You may select, at your option, one of the
 * above-listed licenses.
 */

//! Module queries use bundled BXL. Only the client changes the workspace lock.
use std::fs;
use std::fs::File;
use std::io;
use std::io::Write;
use std::path::Path;
use std::path::PathBuf;

use async_trait::async_trait;
use buck2_client_ctx::common::CommonBuildConfigurationOptions;
use buck2_client_ctx::common::target_cfg::TargetCfgOptions;
use buck2_client_ctx::events_ctx::PartialResultCtx;
use buck2_client_ctx::events_ctx::PartialResultHandler;
use clap::Parser;

use super::BxlCommand;

#[derive(Debug, Parser)]
#[clap(about = "Resolve and inspect workspace modules")]
pub struct ModCommand {
    #[command(subcommand)]
    action: Action,
}

#[derive(Debug, clap::Args)]
struct Options {
    #[command(flatten)]
    config: CommonBuildConfigurationOptions,
    #[command(flatten)]
    targets: TargetCfgOptions,
}

#[derive(Debug, clap::Args)]
struct Import {
    /// Project-relative JSON file with additional exact release records.
    #[arg(long)]
    records: Option<String>,
    /// On missing releases, print {"missing":["package@version", ...]} and leave the lock untouched.
    #[arg(long)]
    report_missing: bool,
    #[command(flatten)]
    config: Options,
}

#[derive(Debug, clap::Args)]
struct Query {
    /// Emit a single JSON object.
    #[arg(long)]
    json: bool,
    #[command(flatten)]
    config: Options,
}

#[derive(Debug, clap::Args)]
struct Module {
    /// Root dependency alias or package identity.
    name: String,
    #[command(flatten)]
    query: Query,
}

impl Query {
    fn into_options(self, args: &mut Vec<String>) -> Options {
        if self.json {
            args.extend(["--json".into(), "true".into()]);
        }
        self.config
    }
}

impl Module {
    fn into_options(self, args: &mut Vec<String>) -> Options {
        args.extend(["--name".into(), self.name]);
        self.query.into_options(args)
    }
}

#[derive(Debug, clap::Subcommand)]
enum Action {
    /// Atomically regenerate .buckconfig.d/modules.lock.
    Resolve(Import),
    /// Move a broken lock to modules.lock.bak at the root before starting a daemon.
    Recover,
    /// Verify the lock and effective workspace configuration.
    Check(Options),
    /// Print the installed dependency graph offline.
    Graph(Query),
    /// Explain a locked source, its aliases and requests offline.
    Explain(Module),
    /// Query a locked module's public targets and workspace binding points.
    Inspect {
        /// List public target labels (canonical labels for transitive dependencies).
        #[arg(long)]
        targets: bool,
        /// Show binding keys, declared defaults and workspace overrides.
        #[arg(long)]
        bindings: bool,
        #[command(flatten)]
        module: Module,
    },
}

#[derive(Debug)]
pub(super) enum Invocation {
    ReadOnly,
    Resolve(Box<Lock>),
}

impl ModCommand {
    pub fn needs_daemon(&self) -> bool {
        !matches!(self.action, Action::Recover)
    }

    pub fn prepare(self, root: &Path) -> io::Result<Option<BxlCommand>> {
        let mut invocation = Invocation::ReadOnly;
        let mut args = Vec::new();
        let (function, options) = match self.action {
            Action::Recover => {
                let _guard = writer(root)?;
                let path = lock_path(root)?;
                // A hard link preserves the exact file and never clobbers an earlier backup.
                fs::hard_link(&path, root.join("modules.lock.bak")).map_err(|e| {
                    io::Error::new(
                        e.kind(),
                        format!("Cannot back up modules.lock to modules.lock.bak: {e}"),
                    )
                })?;
                fs::remove_file(path)?;
                return Ok(None);
            }
            Action::Resolve(i) => {
                invocation = Invocation::Resolve(Box::new(Lock::open(root, &i)?));
                if i.report_missing {
                    args.extend(["--report-missing".into(), "true".into()]);
                }
                if let Some(path) = i.records {
                    args.extend(["--records".into(), path]);
                }
                ("resolve", i.config)
            }
            Action::Check(c) => ("check", c),
            Action::Graph(q) => ("graph", q.into_options(&mut args)),
            Action::Explain(m) => ("explain", m.into_options(&mut args)),
            Action::Inspect {
                targets,
                bindings,
                module,
            } => {
                if targets {
                    args.extend(["--targets".into(), "true".into()]);
                }
                if bindings {
                    args.extend(["--bindings".into(), "true".into()]);
                }
                ("inspect", module.into_options(&mut args))
            }
        };
        let label = format!("buckmod//mod.bxl:{function}");
        let mut cmd = BxlCommand::parse_from(["bxl", &label]);
        cmd.common_ops.config_opts = options.config;
        cmd.target_cfg = options.targets;
        cmd.module = Some(invocation);
        cmd.bxl_opts.bxl_args = args;
        Ok(Some(cmd))
    }
}

fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidInput, message)
}

fn lock_path(root: &Path) -> io::Result<PathBuf> {
    let dir = root.join(".buckconfig.d");
    let path = dir.join("modules.lock");
    if dir.is_symlink() || path.is_symlink() || (path.try_exists()? && !path.is_file()) {
        return Err(invalid("Expected a regular .buckconfig.d/modules.lock"));
    }
    Ok(path)
}

fn existing(root: &Path) -> io::Result<Option<Vec<u8>>> {
    match fs::read(lock_path(root)?) {
        Ok(data) => Ok(Some(data)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

fn writer(root: &Path) -> io::Result<File> {
    // All daemon isolation directories share one destination.
    let guard = File::open(root)?;
    guard.try_lock().map_err(|e| match e {
        fs::TryLockError::WouldBlock => invalid("Another resolver is updating modules.lock"),
        fs::TryLockError::Error(e) => e,
    })?;
    Ok(guard)
}

/// Only the declaration and explicit release records are client-supplied files.
/// Recheck both paths and contents, even when the generated output is identical.
struct Input {
    relative: String,
    bytes: Vec<u8>,
}

impl Input {
    fn read(root: &Path, relative: &str) -> io::Result<Self> {
        let mut path = root.to_owned();
        for part in relative.split('/') {
            if part.is_empty()
                || part == "."
                || part == ".."
                || part.contains('\\')
                || Path::new(part).has_root()
            {
                return Err(invalid("Expected project-relative path"));
            }
            path.push(part);
            if path.is_symlink() {
                return Err(invalid("Expected regular module inputs"));
            }
        }
        if !path.is_file() {
            return Err(invalid(&format!(
                "Missing or invalid module input {relative}"
            )));
        }
        Ok(Self {
            bytes: fs::read(path)?,
            relative: relative.to_owned(),
        })
    }
}

pub(super) struct Lock {
    root: PathBuf,
    _guard: File,
    original: Option<Vec<u8>>,
    inputs: Vec<Input>,
    report_missing: bool,
}

impl std::fmt::Debug for Lock {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("Lock")
            .field("root", &self.root)
            .finish_non_exhaustive()
    }
}

impl Lock {
    fn open(root: &Path, import: &Import) -> io::Result<Self> {
        let guard = writer(root)?;
        let mut inputs = vec![Input::read(root, "MODULE.bzl")?];
        if let Some(path) = import.records.as_deref() {
            inputs.push(Input::read(root, path)?);
        }
        Ok(Self {
            root: root.to_owned(),
            _guard: guard,
            original: existing(root)?,
            inputs,
            report_missing: import.report_missing,
        })
    }

    fn verify(&self) -> io::Result<()> {
        for input in &self.inputs {
            if Input::read(&self.root, &input.relative)?.bytes != input.bytes {
                return Err(invalid(&format!(
                    "{} changed during resolution, retry",
                    input.relative
                )));
            }
        }
        if existing(&self.root)? != self.original {
            return Err(invalid("Lock changed during resolution, retry"));
        }
        Ok(())
    }

    pub(super) fn finish(self, data: Vec<u8>) -> io::Result<Vec<u8>> {
        if self.report_missing && data.starts_with(b"{") {
            self.verify()?;
            return Ok(data);
        }
        if !data.starts_with(b"#") {
            return Err(invalid("Expected a generated module lock"));
        }
        self.install(&data)?;
        Ok(Vec::new())
    }

    fn install(self, data: &[u8]) -> io::Result<()> {
        if self.original.as_deref() == Some(data) {
            return self.verify();
        }
        fs::create_dir_all(self.root.join(".buckconfig.d"))?;
        // Stage outside the directory whose files Buck2 parses as configuration.
        let mut tmp = tempfile::NamedTempFile::new_in(&self.root)?;
        tmp.write_all(data)?;
        let path = lock_path(&self.root)?;
        if self.original.is_some() {
            tmp.as_file()
                .set_permissions(path.metadata()?.permissions())?;
        }
        self.verify()?;
        tmp.persist(path)?;
        Ok(())
    }
}

#[derive(Default)]
pub(super) struct LockBytes(pub Vec<u8>);
#[async_trait]
impl PartialResultHandler for LockBytes {
    type PartialResult = buck2_cli_proto::StdoutBytes;
    async fn handle_partial_result(
        &mut self,
        _ctx: PartialResultCtx<'_>,
        chunk: Self::PartialResult,
    ) -> buck2_error::Result<()> {
        if self.0.len() + chunk.data.len() > 64 * 1024 * 1024 {
            return Err(buck2_error::buck2_error!(
                buck2_error::ErrorTag::Input,
                "Module lock exceeds 64 MiB"
            ));
        }
        self.0.extend_from_slice(&chunk.data);
        Ok(())
    }
}
