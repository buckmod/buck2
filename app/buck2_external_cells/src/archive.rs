/*
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is dual-licensed under either the MIT license found in the
 * LICENSE-MIT file in the root directory of this source tree or the Apache
 * License, Version 2.0 found in the LICENSE-APACHE file in the root directory
 * of this source tree. You may select, at your option, one of the
 * above-listed licenses.
 */

use std::io::BufRead;
use std::io::BufReader;
use std::io::Read;
use std::path::Component;
use std::path::Path;

use buck2_common::dice::data::HasProjectRoot;
use buck2_common::http::HasHttpClient;
use buck2_common::temp_path::TempPath;
use buck2_core::cells::external::ArchiveCellSetup;
use buck2_core::fs::project::ProjectRoot;
use buck2_core::fs::project_rel_path::ProjectRelativePath;
use buck2_core::fs::project_rel_path::ProjectRelativePathBuf;
use buck2_error::BuckErrorContext;
use buck2_error::BuckErrorOptionContext;
use buck2_execute::digest_config::HasDigestConfig;
use buck2_execute::execute::blocking::HasBlockingExecutor;
use buck2_execute::execute::blocking::IoRequest;
use buck2_execute::materialize::http::Checksum;
use buck2_execute::materialize::http::http_download;
use dice::CancellationContext;
use dice::DiceComputations;
use dupe::Dupe;

pub(crate) async fn fetch(
    ctx: &mut DiceComputations<'_>,
    setup: &ArchiveCellSetup,
    path: &ProjectRelativePath,
    cancellations: &CancellationContext,
) -> buck2_error::Result<()> {
    let fs = ctx.get_project_root().await?.dupe();
    let dest = fs.resolve(path);
    let parent = dest
        .parent()
        .internal_error("Expected an external cell parent")?;
    let file = TempPath::new_in(parent)?;
    http_download(
        ctx.per_transaction_data().get_http_client(),
        &fs,
        ctx.global_data().get_digest_config(),
        &fs.relativize(file.path())?,
        &setup.url,
        &Checksum::Sha256(setup.sha256.dupe()),
        false,
    )
    .await?;

    ctx.get_blocking_executor()
        .execute_io(
            Box::new(Unpack {
                file,
                path: path.to_owned(),
            }),
            cancellations,
        )
        .await
        .with_buck_error_context(|| format!("Extracting external cell archive {}", setup.sha256))
}

struct Unpack {
    file: TempPath,
    path: ProjectRelativePathBuf,
}

impl IoRequest for Unpack {
    fn execute(self: Box<Self>, fs: &ProjectRoot) -> buck2_error::Result<()> {
        let dest = fs.resolve(&self.path);
        let staging = TempPath::new_in(dest.parent().internal_error("Missing cell parent")?)?;
        let reader = BufReader::new(std::fs::File::open(self.file.path())?);
        unpack(reader, staging.path().as_ref())?;
        std::fs::rename(staging.path(), dest)?;
        Ok(())
    }
}

// A release URL need not have a file extension. Detect compression from the verified bytes.
fn unpack(mut input: impl BufRead, dest: &Path) -> std::io::Result<()> {
    let input: Box<dyn Read + '_> = match input.fill_buf()? {
        [0x1f, 0x8b, ..] => Box::new(flate2::read::GzDecoder::new(input)),
        [0x28, 0xb5, 0x2f, 0xfd, ..] => Box::new(zstd::stream::read::Decoder::with_buffer(input)?),
        _ => Box::new(input),
    };
    std::fs::create_dir(dest)?;
    let mut archive = tar::Archive::new(input);
    archive.set_overwrite(false);
    archive.set_mask(0o022);
    for entry in archive.entries()? {
        let mut entry = entry?;
        let kind = entry.header().entry_type();
        if kind.is_pax_global_extensions() {
            continue;
        }
        let path = entry.path()?.into_owned();
        if path
            .components()
            .any(|c| !matches!(c, Component::Normal(_) | Component::CurDir))
        {
            return Err(std::io::Error::other(format!(
                "Invalid archive path: {}",
                path.display()
            )));
        }
        // A link could escape a cell even if its target stays within the archive.
        if kind.is_dir() {
            std::fs::create_dir_all(dest.join(path))?;
        } else if !kind.is_file() || !entry.unpack_in(dest)? {
            return Err(std::io::Error::other(format!(
                "Unsupported archive entry: {}",
                path.display()
            )));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::io::Write;

    use buck2_common::temp_path::TempPath;

    use super::unpack;

    fn archive(path: &[u8], kind: tar::EntryType) -> Vec<u8> {
        let mut builder = tar::Builder::new(Vec::new());
        let mut header = tar::Header::new_gnu();
        // Write the bytes directly so the builder also accepts malformed paths.
        header.as_mut_bytes()[..path.len()].copy_from_slice(path);
        header.set_mode(0o644);
        header.set_size(4);
        header.set_entry_type(kind);
        header.set_cksum();
        builder.append(&header, &b"test"[..]).unwrap();
        builder.into_inner().unwrap()
    }

    #[test]
    fn test_archive_formats() {
        let tar = archive(b"release/BUCK", tar::EntryType::Regular);
        let mut gz = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
        gz.write_all(&tar).unwrap();
        let zstd = zstd::stream::encode_all(&tar[..], 1).unwrap();
        for bytes in [tar, gz.finish().unwrap(), zstd] {
            let dest = TempPath::new().unwrap();
            unpack(&bytes[..], dest.path().as_ref()).unwrap();
            assert_eq!(
                std::fs::read(dest.path().as_path().join("release/BUCK")).unwrap(),
                b"test"
            );
        }
    }

    #[test]
    fn test_reject_unsafe_entries() {
        for bytes in [
            archive(b"sub/../BUCK", tar::EntryType::Regular),
            archive(b"/absolute", tar::EntryType::Directory),
            archive(b"link", tar::EntryType::Symlink),
            archive(b"link", tar::EntryType::Link),
            archive(b"pipe", tar::EntryType::Fifo),
        ] {
            let dest = TempPath::new().unwrap();
            assert!(unpack(&bytes[..], dest.path().as_ref()).is_err());
        }
    }
}
