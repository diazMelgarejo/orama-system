# Source-only sibling loading — reference card

Use this card when a hook or script loads helper modules from its own directory and must never run
stale or substituted bytecode. The shell-gotchas hook and its two siblings are the worked example
(2026-12-12).

## Requirements the loader keeps

| Requirement | Why |
| --- | --- |
| Never run a cached `.pyc` | A pyc whose recorded mtime and size match the source is trusted without reading the source. An unchecked-hash pyc is trusted outright. |
| Siblings come from beside the **invoked** path | Installers link the entry point. Use `Path(__file__).absolute().parent`, never `resolve()`. |
| No `sys.modules` lookup | A same-named module imported earlier must not be used in place of the file. |
| Works under `-I` and from any directory | The installer's self-test runs `python3 -IB`, and isolated mode drops the script directory from `sys.path`. |
| No direct `exec`/`eval` builtin call | Aguara TOXIC_002 pairs that call with any credential-path text in the same file, and fails CI. |

`-B` only stops Python **writing** bytecode. It still **reads** an existing pyc.

## The loader

```python
class _SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """A loader that always compiles the source file and never consults cached bytecode."""

    def get_code(self, fullname: str) -> types.CodeType:
        """Compile the current source bytes; a timestamp-valid .pyc may hold different code."""
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


def _load_sibling(name: str) -> types.ModuleType:
    path = str(Path(__file__).absolute().parent / f"{name}.py")
    loader = _SourceOnlyLoader(name, path)
    spec = importlib.util.spec_from_file_location(name, path, loader=loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)  # not registered in sys.modules
    return module
```

The override uses only public `importlib.abc` methods (`get_filename`, `get_data`,
`source_to_code`), which have been stable from 3.11 to 3.13. It reads each file once, so a stat and
read pair has no race window. It changes no interpreter-wide state.

## Alternatives that were measured

| Design | Result |
| --- | --- |
| Plain `spec_from_file_location` + `exec_module` | Runs stale timestamp-valid and unchecked-hash pycs. |
| `sys.pycache_prefix` pointed at an impossible path | Works, but changes global state for every import made while it is set. |
| Overriding `path_stats` to raise `OSError` | Works, but relies on that error being read as "no cache". |
| Direct `exec` of the compiled source text | Works, but fails Aguara TOXIC_002 and returns a dict, not a module. |

## Caveats

- A module that is not in `sys.modules` breaks code that looks itself up by name (pickling,
  `dataclasses` on classes defined in the sibling, `typing.get_type_hints`). Keep siblings free of
  those uses, or register the module deliberately.
- The loader verifies nothing. If the hook directory is writable by an attacker, they can edit the
  source too. The guarantee is "the code that runs is the source on disk now", not integrity.
- Compiling every run costs about 10–20 ms for about 28 KB of source.

## Tests that pin the contract

`tests/test_install_shell_hooks.py` plants, for each sibling, both a timestamp-and-size-matching
pyc and an unchecked-hash pyc, then runs the installed hook and the installer's `--check` and
`--apply`. Replacing `_SourceOnlyLoader` with the default `SourceFileLoader` fails them. Rerun them
on 3.11, 3.12 and 3.13: `uv run --no-project --python 3.11 --with pytest python -m pytest ...`.
