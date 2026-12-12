"""Create or check one disposable transfer fixture. Never connects to a device."""
from argparse import ArgumentParser
import hashlib
from pathlib import Path
import tempfile


MIB = 1 << 20
GIB = 1 << 30
INCIDENT = 1032220842
CASES = {
    'short': (0, 'short.mkv', INCIDENT),
    'long': (1, 'T' + 'Synthetic.Finder.Repro.' * 4 + 'x' * 16 + 'm.mkv', INCIDENT),
    'small': (2, 'small.txt', 777),
    'unicode': (3, 'Δοκιμή-東京-😀.jpg', 301284),
    'extensionless': (4, 'README', 65537),
    'pdf': (5, 'metadata.pdf', 32768),
    'audio': (6, 'audio.mp3', MIB + 5),
    '100MiB': (7, 'video.mp4', 100 * MIB),
    '512MiB': (8, 'archive.zip', 512 * MIB),
    '1GiB': (9, 'one.mkv', GIB),
    '2GiB': (10, 'two.bin', 2 * GIB),
    'ordinary': (11, 'last-normal.bin', 4 * GIB - 14),
    'below': (12, 'below.mkv', 4 * GIB - 1),
    '4GiB': (13, 'four.mp4', 4 * GIB),
    'above': (14, 'above.bin', 4 * GIB + 1),
    '5GiB': (15, 'five.mkv', 5 * GIB),
    '10GiB': (16, 'ten.mkv', 10 * GIB),
    'empty': (17, 'empty', 0),
}


def blocks(seed, size):
    for offset in range(0, size, MIB):
        n = min(MIB, size - offset)
        key = bytes([seed]) + (offset // MIB).to_bytes(4, 'little')
        # Keep each MiB identifiable even when the Mac lacks room for
        # another full local 10 GiB file alongside the WebDAVFS cache.
        yield hashlib.shake_256(key).digest(min(n, 4096) if seed == 16 else n), n


def expected(seed, size, output=None, *, sparse=False):
    sha = hashlib.sha256()
    if output is not None and sparse:
        # Extending at each write can allocate the holes on APFS. Size
        # the new fixture once before writing the scattered prefixes.
        output.truncate(size)
    for data, n in blocks(seed, size):
        block = data.ljust(n, b'\0')
        sha.update(block)
        if output is not None:
            payload = data if sparse else block
            if output.write(payload) != len(payload):
                raise OSError('short fixture write')
            if len(payload) < n:
                output.seek(n - len(payload), 1)
    if output is not None:
        output.truncate(size)
    return sha.hexdigest()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=CASES)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--create', action='store_true', help='create in a new local temporary directory')
    actions.add_argument('--check', type=Path, help='read and verify an existing copy')
    parser.add_argument('--sparse', action='store_true',
                        help='10GiB only, for local reproduction of the Finder sparse-file failure')
    args = parser.parse_args()
    if args.sparse and (not args.create or args.case != '10GiB'):
        parser.error('--sparse requires 10GiB --create')
    seed, name, size = CASES[args.case]
    path = args.check
    if args.create:
        path = Path(tempfile.mkdtemp(prefix='mountora-fixture-')) / name
        print(path, flush=True)
        with path.open('xb') as output:
            digest = expected(seed, size, output, sparse=args.sparse)
    else:
        digest = expected(seed, size)
    print(size, digest, flush=True)
    if path is not None:
        if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
            raise SystemExit('wrong file type or size')
        with path.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if stream.tell() != size or actual != digest:
                raise SystemExit('byte count or SHA-256 mismatch')
        print('verified')


if __name__ == '__main__':
    main()
