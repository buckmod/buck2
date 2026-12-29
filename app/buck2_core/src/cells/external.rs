/*
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is dual-licensed under either the MIT license found in the
 * LICENSE-MIT file in the root directory of this source tree or the Apache
 * License, Version 2.0 found in the LICENSE-APACHE file in the root directory
 * of this source tree. You may select, at your option, one of the
 * above-listed licenses.
 */

use std::fmt;
use std::str::FromStr;
use std::sync::Arc;

use allocative::Allocative;
use buck2_error::buck2_error;
use buck2_fs::paths::PathResultExt;
use buck2_fs::paths::forward_rel_path::ForwardRelativePath;
use buck2_fs::paths::intern_forward_rel_path::IForwardRelativePath;
use derive_more::Display;
use dupe::Dupe;
use pagable::Pagable;

use crate::cells::name::CellName;

#[derive(Debug, Clone, Dupe, Allocative, PartialEq, Eq, Hash, Pagable)]
pub enum ExternalCellOrigin {
    Bundled(CellName),
    Git(GitCellSetup),
    Archive(ArchiveCellSetup),
}

#[derive(Debug, Clone, Dupe, Allocative, PartialEq, Eq, Hash, Pagable)]
pub struct ArchiveCellSetup {
    pub url: Arc<str>,
    pub sha256: Arc<str>,
    pub strip_prefix: IForwardRelativePath,
}

#[derive(
    Debug,
    derive_more::Display,
    Clone,
    Dupe,
    allocative::Allocative,
    PartialEq,
    Eq,
    Hash,
    Pagable
)]
#[display("git({}, {})", git_origin, commit)]
pub struct GitCellSetup {
    pub git_origin: Arc<str>,
    // Guaranteed to be a valid commit hash
    pub commit: Arc<str>,
    pub object_format: Option<GitObjectFormat>,
}

impl ExternalCellOrigin {
    pub fn archive(url: &str, sha256: &str, prefix: &str) -> buck2_error::Result<Self> {
        if !url.starts_with("https://") && !url.starts_with("http://") {
            return Err(buck2_error!(
                buck2_error::ErrorTag::Input,
                "Expected an HTTP(S) URL"
            ));
        }
        GitObjectFormat::Sha256.check(sha256)?;
        Ok(Self::Archive(ArchiveCellSetup {
            url: url.into(),
            sha256: sha256.to_ascii_lowercase().into(),
            strip_prefix: IForwardRelativePath::intern_directly(
                ForwardRelativePath::new(prefix).categorize_input()?,
            ),
        }))
    }

    pub fn git(
        origin: &str,
        commit: &str,
        format: Option<GitObjectFormat>,
    ) -> buck2_error::Result<Self> {
        format
            .as_ref()
            .unwrap_or(&GitObjectFormat::Sha1)
            .check(commit)?;
        Ok(Self::Git(GitCellSetup {
            git_origin: origin.into(),
            commit: commit.into(),
            object_format: format,
        }))
    }
}

impl fmt::Display for ExternalCellOrigin {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Bundled(cell) => write!(f, "bundled({cell})"),
            Self::Git(git) => write!(f, "{git}"),
            Self::Archive(a) => write!(f, "archive({}, {})", a.sha256, a.strip_prefix),
        }
    }
}

#[derive(Debug, Display, Eq, PartialEq, Clone, Dupe, Hash, Allocative, Pagable)]
pub enum GitObjectFormat {
    #[display("sha1")]
    Sha1,
    #[display("sha256")]
    Sha256,
}

impl FromStr for GitObjectFormat {
    type Err = buck2_error::Error;

    fn from_str(s: &str) -> Result<Self, Self::Err> {
        match s {
            "sha1" => Ok(GitObjectFormat::Sha1),
            "sha256" => Ok(GitObjectFormat::Sha256),
            _ => Err(buck2_error!(
                buck2_error::ErrorTag::Input,
                "object_format must be one of `sha1` or `sha256` (got: {})",
                &s,
            )),
        }
    }
}

impl GitObjectFormat {
    pub fn check(&self, s: &str) -> Result<(), buck2_error::Error> {
        match self {
            Self::Sha1 => {
                if s.len() == 40 && s.chars().all(|c| c.is_ascii_hexdigit()) {
                    Ok(())
                } else {
                    Err(buck2_error!(
                        buck2_error::ErrorTag::Input,
                        "not a valid SHA1 digest (got: {})",
                        &s,
                    ))
                }
            }
            Self::Sha256 => {
                if s.len() == 64 && s.chars().all(|c| c.is_ascii_hexdigit()) {
                    Ok(())
                } else {
                    Err(buck2_error!(
                        buck2_error::ErrorTag::Input,
                        "not a valid SHA256 digest (got: {})",
                        &s,
                    ))
                }
            }
        }
    }
}
