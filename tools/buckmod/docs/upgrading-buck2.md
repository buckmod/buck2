# Upgrading the C++ module rules

The consumer selects a single Buck2 build. Its bundled Prelude supplies
the module rule definitions and provider identities for all cells.
Review the [fork maintenance procedure](https://github.com/buckmod/buck2/blob/buckmod/BUCKMOD.md)
before updating the launcher.

## Review the integration points

1. Compare the native library and binary attribute sets with
   [the module declarations](https://github.com/buckmod/buck2/blob/buckmod/prelude/cxx/modules/rules.bzl).
   Check that compiler and linker settings reach the right actions.
2. Follow a PIC translation unit from the P1689 scan and compile command
   into `CxxCompiledUnit`. Check that the native constructors carry its
   diagnostics, debug inputs, coverage notes and object format into
   archive, strip and link actions. Verify shared and static outputs together.
3. Exercise the [fork tests](https://github.com/buckmod/buck2/tree/buckmod/tools/buckmod)
   with Clang and GCC. Check object-only requests, link diamonds, standard
   module isolation and incremental changes to implementation bodies.
4. Run [consumer checks](../../../BUCKMOD.md#buck2-for-buckmod-workspaces), then test
   developer queries and a Git consumer in an independent starter project.
   Select a compiler in that root and verify that imported packages use it.

When changing the project launcher, regenerate and review the workspace lock.
Commit configuration and launcher changes together.
