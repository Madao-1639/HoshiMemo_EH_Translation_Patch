"""Read a Steam depot manifest into a flat file list.

Why this exists: the only trustworthy answer to "what did the patch change in
the game directory" is Steam's own content manifest. Comparing against
`appmanifest_*.acf` (which has no per-file data) or against file sizes is not
enough -- several depot files differ only in content.

Layout: u32 magic, u32 version, then a repeated protobuf field 1
(ContentManifestPayload.FileMapping). Entry fields:

    1 = path (UTF-8)
    2 = size
    3 = flags          (64 = directory)
    4 = sha1 of the chunked manifest (NOT the file hash)
    5 = sha1 of the file  <- what Steam's "verify integrity" compares
    6 = repeated chunk descriptors

Field 4 is a trap: it looks like a file hash and it is not. Sizes always match
for a modified file whose length was preserved, so only field 5 distinguishes.

Older Steam builds store the payload uncompressed right after the header; newer
ones wrap it in a SHA-1 + section checksums. Both are handled by scanning for
field-1 length-delimited records.
"""
import hashlib
import json
import os
import struct


def varint(d, o):
    r = 0
    s = 0
    while True:
        b = d[o]
        o += 1
        r |= (b & 0x7f) << s
        if not b & 0x80:
            break
        s += 7
    return r, o


def pb(d):
    o = 0
    out = []
    while o < len(d):
        k, o = varint(d, o)
        f, wt = k >> 3, k & 7
        if wt == 0:
            v, o = varint(d, o)
        elif wt == 2:
            ln, o = varint(d, o)
            v = d[o:o + ln]
            o += ln
        elif wt == 5:
            v = d[o:o + 4]
            o += 4
        elif wt == 1:
            v = d[o:o + 8]
            o += 8
        else:
            raise ValueError('bad wire type %d at %d' % (wt, o))
        out.append((f, wt, v))
    return out


def load(path):
    d = open(path, 'rb').read()
    body = d[8:]
    o = 0
    files = []
    while o < len(body):
        try:
            k, o2 = varint(body, o)
        except IndexError:
            break
        f, wt = k >> 3, k & 7
        if wt != 2:
            break
        ln, o3 = varint(body, o2)
        if o3 + ln > len(body):
            break
        m = {}
        for ff, ww, vv in pb(body[o3:o3 + ln]):
            m.setdefault(ff, []).append(vv)
        files.append({
            'path': m.get(1, [b''])[0].decode('utf-8', 'surrogateescape'),
            'size': m.get(2, [0])[0],
            'flags': m.get(3, [0])[0],
            'sha1': m.get(5, [b''])[0].hex(),
        })
        o = o3 + ln
    return files


def sha1_file(path, bufsize=1 << 22):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(bufsize), b''):
            h.update(b)
    return h.hexdigest()


def save_cache(files, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        json.dump(files, f, ensure_ascii=False, indent=1)


def load_cache(path):
    with open(path, encoding='utf-8', errors='surrogateescape') as f:
        return json.load(f)


if __name__ == '__main__':
    import sys
    fs = load(sys.argv[1])
    print(len(fs), 'entries', sum(x['size'] for x in fs), 'bytes')
    if len(sys.argv) > 2:
        save_cache(fs, sys.argv[2])
        print('wrote', sys.argv[2])
