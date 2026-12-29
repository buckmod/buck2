---
id: external_cells
title: External Cells
---

Normally, buck2 requires source files to be checked into the repo. However, this
is sometimes inconvenient. It makes distribution of the prelude hard, and users
may want to pull in third party dependencies without vendoring them or using
source control tricks.

To help support these use cases, buck2 has a concept of "external cells."
External cells act much like [normal cells], except that instead of having their
source files checked into the repo, the source files have some alternative
origin.

[normal cells]: ../../../concepts/buckconfig#cells

## Setting up an external cell

Configuring an external cell looks much like configuring a regular cell. First,
add the cell to the `cells` section of your `.buckconfig` like normal:

```ini
[cells]
  prelude = some/path
```

The external cell's files won't actually be generated in the repo. However, you
still need to provide a path for it - this path influences the handling of tree
files, since those cross cell boundaries. It's also used for
`expand-external-cell`, more on that below.

Next, add an entry to the `external_cells` buckconfig section that specifies the
"origin" of the external cell given an alias. This tells buck2 where you want to
get the cell from, if not files in the source repo.

```ini
[external_cells]
  prelude = bundled
```

For the `bundled` origin, that's it. Other origins may require additional
configuration.

## Origins

Buck2 supports `bundled`, `git`, `archive`, and `disabled` origins.

### The `bundled` origin

The bundled origin can only be used with the `prelude` cell, and provides access
to a copy of the prelude that is bundled as part of the buck2 binary. This is
useful as an easier-to-install alternative to vendoring or submoduling the
prelude.

### The `git` origin

The `git` origin indicates that an external cell's content should be loaded from
some git repo. It accepts two additional configuration parameters, `git_origin`
and `commit_hash`, like this:

```ini
[cells]
  root = .
  libfoo = libfoo

[external_cells]
  libfoo = git

[external_cell_libfoo]
  git_origin = https://github.com/facebook/foo
  commit_hash = <sha1sum>
```

The `commit_hash` value must be a full commit hash, it cannot be eg a branch
name. It must be a sha1, unless `object_format = sha256` is set in the same
section.

### The `archive` origin

Use an archive cell when a dependency ships build files or Starlark rules in a
release tarball. Buck2 fetches the archive on first access, so `load()` and
`glob()` can read its contents during package loading.

```ini
[cells]
  root = .
  foo = vendor/foo

[external_cells]
  foo = archive

[external_cell_foo]
  url = https://example.org/foo-1.0.tar.gz
  sha256 = <64 hexadecimal digits>
  strip_prefix = foo-1.0
```

Set `sha256` to the digest of the downloaded bytes. Buck2 verifies it before
extracting the archive. The URL must use HTTP or HTTPS. Buck2 accepts plain,
gzip-compressed and zstd-compressed tar archives containing regular files and
directories. Links, special files, absolute paths and parent components are
rejected, including outside the selected subdirectory.

The optional `strip_prefix` selects a directory inside the archive as the cell
root. Use a normalized relative path such as `foo-1.0/rules`. Omit it to expose
the entire archive. In the example, `foo//:defs.bzl` refers to
`foo-1.0/defs.bzl`, and `expand-external-cell foo` copies the contents of
`foo-1.0` to `vendor/foo`.

Cells with the same digest share the extracted tree within a build output
directory, even when they select different subdirectories. The digest is part
of the source paths passed to actions. Publish independently updated source
packages as separate archives to keep unrelated edits from changing those paths.

### The `disabled` origin

The `disabled` origin indicates that the cell is a normal cell, not an external
cell. It is equivalent to the cell not being present in the `external_cells`
buckconfig section.

## Expanding external cells

Because external cells only represent a different way to access source files,
buck2 provides an `expand-external-cell` command. This command will make a copy
of the external cell into the path in the repo you specified for your cell. By
commenting out the `external_cells` buckconfig entry, this allows you to make
direct edits to the cell's files in your repo.

## Details & Limitations

- External cells can only be configured in the project root's `.buckconfig`.
  This also means that there is no support for "transitive" external cells, ie
  an external cell cannot specify additional external cells to pull in.
- External cells cannot have nested cells inside them.
- The `cells` buckconfig section of external cells is ignored. This is done to
  ensure that when using an external cell to access some dependency in a git
  repo, that git repo can still be an independently building project that
  specifies its own toolchain and prelude configuration.

  Because of this difference between external and non-external cells, it's
  possible that running `buck2 expand-external-cell` may not produce a working
  cell immediately, but instead require you to delete the `cells` section first.

  `cell_aliases` still work just like with regular cells.
