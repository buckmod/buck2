# Compiler compatibility

## Regression graphs

Run `python3 tools/buckmod/modules.py -c smoke.compiler=clang` in
[the fork](https://github.com/buckmod/buck2/tree/buckmod) and repeat with
`smoke.compiler=gcc`. The tests require the standard module sources
for each compiler.

The link fixture shares a base module through a re-export and a private
edge. A private native archive belongs to the base library. The executable
runs with static, static PIC and shared linkage. The test reads Buck2's
action log after a no-op build, an implementation edit and an interface
edit. It checks direct importers and leaves downstream BMI propagation
to each compiler. Two configured aliases build differently optimized
standard modules together and switch back to each previously built output.
