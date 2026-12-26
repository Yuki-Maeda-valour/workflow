#!/usr/bin/env python3
"""Intel Mac の比較の道具(Homebrew の bash と GNU の道具)を 1 回だけ用意し、同じ run の比較のジョブへ渡す(#569)。"""
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from binary_tools import sha256
from make_dist import read_json, write_json
from source_input_hash import ROOT, git, source_input_hash

PLATFORM = 'macos-x86_64'
FORMULAE = ('bash', 'grep', 'coreutils', 'findutils')
PREFIX = Path('/usr/local')
ARCHIVE = 'mac-tools.tar'
RECORD = 'mac-tools.json'
NAME = re.compile(r'[a-z0-9][a-z0-9@+._-]*')
VERSION = re.compile(r'[A-Za-z0-9][A-Za-z0-9+._-]*')
MAX_BYTES = 1024 * 1024 * 1024
# 版の最初の行を控える道具(opt の下の相対パス)。
VERSION_TOOLS = {'bash': 'bash/bin/bash', 'grep': 'grep/libexec/gnubin/grep', 'ls': 'coreutils/libexec/gnubin/ls',
                 'stat': 'coreutils/libexec/gnubin/stat', 'sha256sum': 'coreutils/libexec/gnubin/sha256sum',
                 'find': 'findutils/libexec/gnubin/find', 'xargs': 'findutils/libexec/gnubin/xargs'}


def run(argv, *, capture=False):
    print('+ ' + ' '.join(map(str, argv))[:400], file=sys.stderr, flush=True)
    done = subprocess.run(list(map(str, argv)), check=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE if capture else None, text=capture)
    return done.stdout if capture else None


def identity():
    return {'schema_version': 1, 'platform': PLATFORM,
            'source_commit': git(ROOT, 'rev-parse', 'HEAD').decode().strip(),
            'source_input_sha256': source_input_hash(ROOT), 'run_id': os.environ['GITHUB_RUN_ID']}


def tool_versions():
    versions = {name: run([PREFIX / 'opt' / path, '--version'], capture=True).splitlines()[0]
                for name, path in VERSION_TOOLS.items()}
    return versions


def closure():
    names = set(run(['brew', 'deps', '--union', '--formula', *FORMULAE], capture=True).split()) | set(FORMULAE)
    kegs = {}
    for name in sorted(names):
        target = os.readlink(PREFIX / 'opt' / name)
        parts = PurePosixPath(target).parts
        if parts[:3] != ('..', 'Cellar', name) or len(parts) != 4:
            raise ValueError(f'opt のリンクの形が違います: {name} -> {target}')
        kegs[name] = parts[3]
    return kegs


def linked_libraries(folder):
    files = []
    for path in sorted(folder.rglob('*')):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open('rb') as source:
            if source.read(4) in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe'):
                files.append(path)
    found = set()
    for start in range(0, len(files), 100):
        for line in run(['otool', '-L', *files[start:start + 100]], capture=True).splitlines():
            if line.startswith('\t'):
                found.add(line.strip().split(' (')[0])
    return len(files), found
