"""binoracle — differential testing for binaries you don't have source for.

The original binary is the specification. binoracle loads it into an emulator,
calls individual functions with controlled inputs, reads back the results, and
turns those runs into fixtures your reimplementation is tested against.

See docs/architecture.md for the design; README.md for the pitch.
"""

__version__ = "0.1.0"
