"""Generate one shared, disposable folder workload or compare two local copies."""
import argparse
import hashlib
from pathlib import Path
from statistics import median
from math import ceil
from tempfile import mkdtemp

def manifest(folder):
    result = {}
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError('Expected a local folder')
    for path in folder.rglob('*'):
        if path.is_symlink():
            raise ValueError('Unexpected link')
        if path.is_file():
            with path.open('rb') as stream:
                result[path.relative_to(folder).as_posix()] = (
                    path.stat().st_size, hashlib.file_digest(stream, 'sha256').hexdigest())
    if not result:
        raise ValueError('Empty dataset')
    return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--create', action='store_true')
    mode.add_argument('--compare', type=Path, nargs=2)
    mode.add_argument('--seconds', type=float, nargs='+')
    args = parser.parse_args()
    if args.seconds:
        samples = sorted(args.seconds)
        if not all(0 < x < float('inf') for x in samples):
            parser.error('Use positive finite durations')
        print(len(samples), 'median', median(samples), 'p95', samples[ceil(.95 * len(samples))-1])
    elif args.create:
        root = Path(mkdtemp(prefix='mountora-comparison-'))
        print(root, flush=True)
        for i in range(4000):
            folder = root / ('flat' if i < 2000 else f'nested/{i//100}/{i//10}')
            folder.mkdir(parents=True, exist_ok=True)
            with (folder/f'{i}.bin').open('xb') as out:
                out.write(hashlib.shake_256(i.to_bytes(4,'little')).digest(4096))
    elif manifest(args.compare[0]) != manifest(args.compare[1]):
        raise SystemExit('Mismatch in path, size or SHA-256')
    else:
        print('Verified all paths, sizes and SHA-256 values')

if __name__ == '__main__':
    main()
