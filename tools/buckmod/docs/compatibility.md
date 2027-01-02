# Compiler compatibility

## Regression graphs

Run `python3 tools/buckmod/regression.py --suite cpp` in the
[fork](../../../BUCKMOD.md#maintain-the-branch). The suite builds Buck2
and exercises Clang and GCC with their standard library module sources.
It also builds a consumer against a local producer, edits the interface
and switches to a pinned Git revision of the same producer.

The link fixture shares a base module through a re-export and a private
edge. A private native archive belongs to the base library. The executable
runs with static, static PIC and shared linkage. The test reads Buck2's
action log after a no-op build, an implementation edit and an interface
edit. It checks direct importers and leaves downstream BMI propagation
to each compiler. Two configured aliases build differently optimized
standard modules together and switch back to each previously built output.
