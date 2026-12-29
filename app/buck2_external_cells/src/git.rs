/*
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is dual-licensed under either the MIT license found in the
 * LICENSE-MIT file in the root directory of this source tree or the Apache
 * License, Version 2.0 found in the LICENSE-APACHE file in the root directory
 * of this source tree. You may select, at your option, one of the
 * above-listed licenses.
 */

use std::process::Command;
use std::process::ExitStatus;
use std::process::Stdio;
use std::sync::LazyLock;

use buck2_core::cells::external::GitCellSetup;
use buck2_core::fs::project_rel_path::ProjectRelativePath;
use buck2_core::fs::project_rel_path::ProjectRelativePathBuf;
use buck2_error::BuckErrorContext;
use buck2_execute::execute::blocking::HasBlockingExecutor;
use buck2_execute::execute::blocking::IoRequest;
use buck2_execute::execute::clean_output_paths::CleanOutputPaths;
use buck2_fs::fs_util;
use buck2_fs::paths::abs_norm_path::AbsNormPath;
use buck2_fs::paths::forward_rel_path::ForwardRelativePath;
use buck2_util::process::background_command;
use dice::CancellationContext;
use dice::DiceComputations;
use dupe::Dupe;

#[derive(buck2_error::Error, Debug)]
#[buck2(tag = Tier0)]
enum GitError {
    #[error("Error fetching external cell with git, exit code: {exit_code:?}, stderr:\n{stderr}")]
    Unsuccessful {
        exit_code: ExitStatus,
        stderr: String,
    },
}

struct GitFetchIoRequest {
    setup: GitCellSetup,
    path: ProjectRelativePathBuf,
}

impl IoRequest for GitFetchIoRequest {
    fn execute(
        self: Box<Self>,
        project_fs: &buck2_core::fs::project::ProjectRoot,
    ) -> buck2_error::Result<()> {
        let path = project_fs.resolve(&self.path);
        fs_util::create_dir_all(path.clone())?;

        /// Remove some `GIT_` environment variables exposed by `git`.
        ///
        /// From `prek`. MIT-licensed, Copyright (c) 2024 j178.
        ///
        /// See: <https://github.com/j178/prek/blob/7780f1149565ff430b86be1f688dce7f680c6760/crates/prek/src/git.rs#L49-L77>
        static GIT_ENV_TO_REMOVE: LazyLock<Vec<String>> = LazyLock::new(|| {
            let keep = &[
                "GIT_EXEC_PATH",
                "GIT_SSH",
                "GIT_SSH_COMMAND",
                "GIT_SSL_CAINFO",
                "GIT_SSL_NO_VERIFY",
                "GIT_CONFIG_COUNT",
                "GIT_CONFIG_PARAMETERS",
                "GIT_HTTP_PROXY_AUTHMETHOD",
                "GIT_ALLOW_PROTOCOL",
                "GIT_ASKPASS",
            ];

            std::env::vars()
                .map(|(key, _value)| key)
                .filter(|key| {
                    key.starts_with("GIT_")
                        && !key.starts_with("GIT_CONFIG_KEY_")
                        && !key.starts_with("GIT_CONFIG_VALUE_")
                        && !keep.contains(&key.as_str())
                })
                .collect()
        });

        // FIXME(JakobDegen): Ideally we'd use libgit2 directly here instead of shelling out, but
        // unfortunately the third party situation for that library in fbsource isn't great, so
        // let's do this for now
        fn run_git(cwd: &AbsNormPath, f: impl FnOnce(&mut Command)) -> buck2_error::Result<()> {
            let mut cmd = background_command("git");
            f(&mut cmd);
            // If the user has Git environment variables set, they can cause this Git command to
            // operate on the wrong repo.
            for name in &*GIT_ENV_TO_REMOVE {
                cmd.env_remove(name);
            }

            let output = cmd
                .current_dir(cwd)
                .stderr(Stdio::piped())
                .stdout(Stdio::null())
                .output()
                .buck_error_context("Could not run git to fetch external cell")?;

            if !output.status.success() {
                return Err(GitError::Unsuccessful {
                    exit_code: output.status,
                    stderr: String::from_utf8_lossy(&output.stderr).to_string(),
                }
                .into());
            }

            Ok(())
        }

        run_git(&path, |c| {
            match &self.setup.object_format {
                None => c.arg("init"),
                Some(object_format) => c
                    .arg("init")
                    .arg("--object-format")
                    .arg(object_format.to_string()),
            };
        })?;

        run_git(&path, |c| {
            c.arg("fetch")
                .arg(self.setup.git_origin.as_ref())
                .arg(self.setup.commit.as_ref());
        })?;

        run_git(&path, |c| {
            c.arg("reset").arg("--hard").arg("FETCH_HEAD");
        })?;

        Ok(())
    }
}

pub(crate) async fn fetch(
    ctx: &DiceComputations<'_>,
    setup: &GitCellSetup,
    path: &ProjectRelativePath,
    cancellations: &CancellationContext,
) -> buck2_error::Result<()> {
    let io = ctx.get_blocking_executor();
    io.execute_io(
        Box::new(GitFetchIoRequest {
            setup: setup.dupe(),
            path: path.to_owned(),
        }),
        cancellations,
    )
    .await?;

    // Unfortunately, there's no way to ask git not to create this, but it's important that we
    // delete it so that we don't use it or waste cycles hashing it.
    io.execute_io(
        Box::new(CleanOutputPaths {
            paths: vec![path.join(ForwardRelativePath::new(".git").unwrap())],
        }),
        cancellations,
    )
    .await
}
