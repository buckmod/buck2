/*
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * This source code is dual-licensed under either the MIT license found in the
 * LICENSE-MIT file in the root directory of this source tree or the Apache
 * License, Version 2.0 found in the LICENSE-APACHE file in the root directory
 * of this source tree. You may select, at your option, one of the
 * above-listed licenses.
 */

//! Only the bundled resolver evaluates manifests and reads unregistered sources.
use allocative::Allocative;
use buck2_build_api::bxl::types::BxlFunctionLabel;
use buck2_common::file_ops::metadata::RawPathMetadata;
use buck2_core::cells::CellResolver;
use buck2_core::cells::cell_path::CellPath;
use buck2_core::cells::external::ExternalCellOrigin;
use buck2_core::cells::paths::CellRelativePath;
use buck2_error::ErrorTag;
use buck2_error::buck2_error;
use buck2_fs::paths::PathResultExt;
use buck2_fs::paths::forward_rel_path::ForwardRelativePath;
use derivative::Derivative;
use derive_more::Display;
use futures::FutureExt;
use starlark::any::ProvidesStaticType;
use starlark::environment::Globals;
use starlark::environment::Module;
use starlark::eval::Evaluator;
use starlark::syntax::AstModule;
use starlark::syntax::Dialect;
use starlark::syntax::ast::AssignTarget;
use starlark::syntax::ast::AstStmt;
use starlark::syntax::ast::Expr;
use starlark::syntax::ast::Stmt;
use starlark::values::NoSerialize;
use starlark::values::StarlarkValue;
use starlark::values::Trace;
use starlark::values::Value;
use starlark::values::ValueOf;
use starlark::values::ValueTyped;
use starlark::values::dict::StarlarkDict;
use starlark::values::starlark_value;
use starlark::values::string::StarlarkStr;

use super::BxlContext;
use super::fs::read_regular_file;

const LOCK: &str = ".buckconfig.d/modules.lock";

pub(crate) enum ResolverAccess {
    Sources,
    LockedGraph,
}

pub(crate) fn require_resolver(
    label: &BxlFunctionLabel,
    cells: &CellResolver,
) -> buck2_error::Result<ResolverAccess> {
    let cell = label.bxl_path.cell();
    if cell.as_str() == "buckmod"
        && matches!(cells.get(cell)?.external(), Some(ExternalCellOrigin::Bundled(id)) if *id == cell)
        && label.bxl_path.path().path().as_str() == "mod.bxl"
    {
        match label.name.as_str() {
            "resolve" | "check" => return Ok(ResolverAccess::Sources),
            "graph" | "explain" | "inspect" => return Ok(ResolverAccess::LockedGraph),
            _ => {}
        }
    }
    Err(buck2_error!(
        ErrorTag::Input,
        "Only the bundled resolver (buckmod//mod.bxl) can access module inputs"
    ))
}

#[derive(
    ProvidesStaticType,
    Derivative,
    Display,
    Trace,
    NoSerialize,
    Allocative
)]
#[derivative(Debug)]
#[display("{:?}", self)]
#[allocative(skip)]
pub(crate) struct ModuleSources<'v> {
    #[derivative(Debug = "ignore")]
    ctx: ValueTyped<'v, BxlContext<'v>>,
}

impl<'v> ModuleSources<'v> {
    pub(super) fn new(ctx: ValueTyped<'v, BxlContext<'v>>) -> buck2_error::Result<Self> {
        let access = require_resolver(ctx.current_bxl().label(), ctx.cell_resolver())?;
        if let ResolverAccess::LockedGraph = access {
            return Err(buck2_error!(
                ErrorTag::Input,
                "Inspection reads only the installed lock"
            ));
        }
        Ok(Self { ctx })
    }
}

fn valid_manifest(statement: &AstStmt) -> bool {
    let statements = match &statement.node {
        Stmt::Statements(xs) => xs.as_slice(),
        _ => std::slice::from_ref(statement),
    };
    let Some((last, bindings)) = statements.split_last() else {
        return false;
    };
    for stmt in bindings {
        let Stmt::Assign(binding) = &stmt.node else {
            return false;
        };
        let AssignTarget::Identifier(name) = &binding.lhs.node else {
            return false;
        };
        if matches!(
            name.node.ident.as_str(),
            "module" | "git" | "archive" | "local" | "checkout"
        ) {
            return false;
        }
    }
    let Stmt::Expression(expr) = &last.node else {
        return false;
    };
    let Expr::Call(function, _) = &expr.node else {
        return false;
    };
    matches!(&function.node, Expr::Identifier(id) if id.node.ident == "module")
}

fn declaration(source: String, api: String) -> starlark::Result<serde_json::Value> {
    let globals = Globals::standard();
    let dialect = Dialect {
        enable_load: false,
        enable_def: false,
        enable_lambda: false,
        ..Dialect::Standard
    };
    let ast = AstModule::parse("MODULE.bzl", source, &dialect)?;
    if !valid_manifest(ast.statement()) {
        return Err(buck2_error!(
            ErrorTag::Input,
            "MODULE.bzl expects bindings followed by one module(...) declaration"
        )
        .into());
    }
    // Constructor definitions and the user expression share only this temporary
    // module. Neither evaluator has a Buck loader, configuration or BXL context.
    Module::with_temp_heap(|env| {
        let api = AstModule::parse(
            "buckmod//declarations.bzl",
            api,
            &Dialect {
                enable_keyword_only_arguments: true,
                ..Dialect::Standard
            },
        )?;
        Evaluator::new(&env).eval_module(api, &globals)?;
        let mut eval = Evaluator::new(&env);
        let value = eval.eval_module(ast, &globals)?;
        Ok(value.to_json_value()?)
    })
}

#[starlark_value(type = "bxl.ModuleSources", no_freeze)]
impl<'v> StarlarkValue<'v> for ModuleSources<'v> {
    /// Evaluate exactly one root declaration against the embedded API.
    #[starlark(method)]
    fn manifest(
        this: &'v ModuleSources<'v>,
        eval: &mut Evaluator<'v, '_, '_>,
    ) -> starlark::Result<Value<'v>> {
        let (source, api) = this.ctx.via_dice(eval, |ctx| {
            ctx.via(|dice| {
                async {
                    let cells = this.ctx.cell_resolver();
                    let root = CellPath::new(
                        cells.root_cell(),
                        CellRelativePath::unchecked_new("MODULE.bzl"),
                    );
                    let api = CellPath::new(
                        this.ctx.cell_name(),
                        CellRelativePath::unchecked_new("declarations.bzl"),
                    );
                    Ok((
                        read_regular_file(dice, root, root).await?,
                        read_regular_file(dice, api, api).await?,
                    ))
                }
                .boxed_local()
            })
        })?;
        Ok(eval.heap().alloc(declaration(source, api)?).to_value())
    }

    #[starlark(method)]
    fn self_alias(
        this: &'v ModuleSources<'v>,
        name: &str,
        eval: &mut Evaluator<'v, '_, '_>,
    ) -> starlark::Result<bool> {
        use buck2_common::legacy_configs::dice::HasLegacyConfigs;
        use buck2_common::legacy_configs::key::BuckconfigKeyRef;
        Ok(this.ctx.via_dice(eval, |ctx| {
            ctx.via(|dice| {
                async {
                    let alias = dice
                        .get_legacy_config_property(
                            this.ctx.cell_resolver().root_cell(),
                            BuckconfigKeyRef {
                                section: "cell_aliases",
                                property: name,
                            },
                        )
                        .await?;
                    Ok(alias.as_deref() == Some("root"))
                }
                .boxed_local()
            })
        })?)
    }

    /// Read the public lock of a pinned source before it has a cell name.
    /// Only the bundled resolver may fetch sources during evaluation.
    #[starlark(method)]
    fn read_lock(
        this: &'v ModuleSources<'v>,
        pin: ValueOf<'v, StarlarkDict<'v, StarlarkStr, StarlarkStr>>,
        eval: &mut Evaluator<'v, '_, '_>,
    ) -> starlark::Result<String> {
        use buck2_common::external_cells::EXTERNAL_CELLS_IMPL;
        use buck2_core::cells::external::GitObjectFormat;
        use buck2_core::cells::i_cell_relative_path::ICellRelativePath;

        let field = |key| pin.get_str(key).and_then(|v| v.unpack_str());
        let local = field("path");
        let git = field("git").zip(field("commit"));
        let archive = field("url").zip(field("sha256"));
        let prefix = field("strip_prefix").unwrap_or("");
        Ok(this.ctx.via_dice(eval, |ctx| {
            ctx.via(|dice| {
                async {
                    let cell = this.ctx.cell_name();
                    if let Some(origin) = local {
                        let cells = this.ctx.cell_resolver();
                        let relative = format!("{origin}/{LOCK}");
                        let relative = CellRelativePath::new(
                            ForwardRelativePath::new(&relative).categorize_input()?,
                        );
                        let path = CellPath::new(cells.root_cell(), relative);
                        let actual = cells.get_cell_path(&cells.resolve_path(path)?);
                        if path != actual
                            && (actual.path().as_str() != LOCK
                                || cells.get(actual.cell())?.external().is_some())
                        {
                            return Err(buck2_error!(
                                ErrorTag::Input,
                                "Invalid local module mount: {origin}"
                            ));
                        }
                        return read_regular_file(dice, path, actual).await;
                    }
                    let spec = match (git, archive) {
                        (Some((origin, version)), None)
                            if prefix.is_empty()
                                && ["https://", "ssh://", "file:///"]
                                    .iter()
                                    .any(|scheme| origin.starts_with(scheme)) =>
                        {
                            let format = (version.len() == 64).then_some(GitObjectFormat::Sha256);
                            ExternalCellOrigin::git(origin, version, format)?
                        }
                        (None, Some((url, sha256))) => {
                            ExternalCellOrigin::archive(url, sha256, prefix)?
                        }
                        _ => return Err(buck2_error!(ErrorTag::Input, "Invalid module source")),
                    };
                    let ops = EXTERNAL_CELLS_IMPL
                        .get()?
                        .get_file_ops_delegate(dice, cell, spec)
                        .await?;
                    let dir = ICellRelativePath::intern_directly(CellRelativePath::unchecked_new(
                        ".buckconfig.d",
                    ));
                    let lock =
                        ICellRelativePath::intern_directly(CellRelativePath::unchecked_new(LOCK));
                    if !matches!(
                        ops.read_path_metadata_if_exists(dice, dir).await?,
                        Some(RawPathMetadata::Directory)
                    ) || !matches!(
                        ops.read_path_metadata_if_exists(dice, lock).await?,
                        Some(RawPathMetadata::File(_))
                    ) {
                        return Err(buck2_error!(
                            ErrorTag::Input,
                            "Missing or invalid .buckconfig.d/modules.lock"
                        ));
                    }
                    ops.read_file_if_exists(dice, lock).await?.ok_or_else(|| {
                        buck2_error!(ErrorTag::Input, "Missing .buckconfig.d/modules.lock")
                    })
                }
                .boxed_local()
            })
        })?)
    }
}
