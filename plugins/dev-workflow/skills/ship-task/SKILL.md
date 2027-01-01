---
name: ship-task
description: タスクの設計から実装・ドキュメント同期・PR 作成までを 1 コマンドで一気通貫に実行する。「まるっとやって」「タスクを作って実装から PR まで一気に」「一気通貫でやって」「設計から PR まで通して」と言われたときに使う。/create-task で設計書を作り、要件に不明が残らなければ /do-task で実装・検証・レビュー、/update-doc --task で doc を同期し、作業ブランチで commit・push して PR を開く。設計の情報が欠ければ設計書だけ返し、品質ゲート赤・スコープ縮小・レビュー未収束では停止して PR を作らない。既存のタスク MD または Issue から回すときは --task、無人ループのイテレーションは --unattended(人に確かめる場面で止まらず、保留か失敗扱いにする)、発見ループのイテレーションは --discover=<発見元> --unattended(発見元が積んだ候補_ だけを PR にする)を使う。工程を個別に回したいときは各スキルを直接呼ぶ。
argument-hint: "<タスク内容の説明> | --task=<タスク MD | #番号 | Issue URL> [--unattended] [--design-only] [--no-pr] [--branch=<名前>] [--refactor [対象]] [--compact] [--reviewers=1|3] [--runners=<名前,...>] | --discover=<発見元> --unattended [--no-pr]"
---

# ship-task — 設計 → 実装 → doc 同期 → PR の一気通貫実行

## 原則

1. **薄いオーケストレーターに徹する**。工程の中身は既存スキル(/create-task・/do-task・/update-doc)が持つ。このスキルは順序・続行判定・commit・push・PR だけを担い、各スキルの手順を再定義しない
   - 例外として、Phase 4.5(取り込み・衝突の解決・レビューし直し・PR の前の手順と、それらを内蔵の implementer(実装を受け持つ AI)に任せること)は、このスキルが [references/integration.md](references/integration.md) の手順で行う。
2. **既定は走り切る**。工程間でいちいち確認を取らない。止まるのは下の「停止条件」に該当したときだけ(知らせずに続けることも、無意味な確認も避ける)
   - 他人が作った Issue は、本文が変わった後の実行用の再取得で確認を取り直す。回数と理由は [Issue 方式の契約](../do-task/references/github-issue.md) §5〜6 に従い、Phase 0 で予告する。
3. **要件不明のまま実装しない**。設計に必要な情報が欠けている場合は /create-task の中で確認する。それでも不明が残るなら、設計書を成果物として返し実装へ進まない(誤った物を全力で作らないため)
4. **PR は「緑」でしか開かない**。
   - ここでの緑は、品質ゲート(書式・型・テスト・ビルドの自動の検査)が緑・レビューが全員 APPROVED・実動確認(実際に動かして、変更どおりに動くかを見る確認)が「実施済」か「実施不能」(状態の定義は /do-task の Phase 5.5 の表)の 3 つが揃うこと。
   - 対話で PR を開く前に、取り込み先の最新を取り込み、品質ゲートを流し直す(Phase 4.5)。衝突したときは解いてレビューし直す。
   - 揃わない状態で PR を作らない。
   - 停止時は作業ブランチと commit を残し、何が未達かを報告する。
   - 発見のイテレーション(無人ループの 1 回分の実行。`--discover`)の「緑」は、[references/discover-mode.md](references/discover-mode.md) の照合(照らし合わせて確かめること)にすべて通ったこと
     - 品質ゲート・レビュー・実動確認は、採用の後の /create-task・/do-task で行う(design §5-20 の例外)
5. **git 操作の範囲を明示する**。ブランチ作成・commit・push・PR 作成はこのスキルの責務だが、取り込み先(PR の base)への merge はしない(Phase 4.5 で取り込み先を作業ブランチへ merge するのは除く)。レビュアーの自動アサインもしない
6. **無人モードは正本(ほかが合わせる元)に従う**。
   - `--unattended` のときは、人に確かめる場面で止まらず「自動で答える / 保留 / 失敗扱い」のどれかにする。
   - 人に確かめる場面ごとの扱い・保留の手順・イテレーションの中の照合・結末・限界は [references/unattended-mode.md](references/unattended-mode.md) が正本(以下の各所には 1 行の分岐だけを置く)。
   - 発見のイテレーションに固有の前提・工程・照合・結末は references/discover-mode.md が正本。
   - `--unattended` の入口では、現在の配布元を信頼の起点として環境の控えとコピーを作り、その後にコピー内の無人契約を読む。手順は下の「無人入口」。

7. **人が読む文(報告・質問・PR と Issue の本文・作る文書・コミットメッセージ)を書く前に [../do-task/references/writing-for-people.md](../do-task/references/writing-for-people.md) を読み、それに従う**
   - わかりやすさの決まり・言い換え表・字面を変えない行と語・口調の決め方。このファイルに届かないときは、権威参照ファイル(AI への指示をまとめたプロジェクトのファイル)の「応答の書き方」節と、口調の決まりを書いた節に従い、届かないことを報告に書く
8. **worktree は並行作業のときだけ作る**(design §5-26)。
   - 1 つのエージェントの作業はリポジトリ本体で行う。複数のエージェントが同じリポジトリを並行して触るときだけ、`<repo>/.claude/worktrees/<名前>` に作る。作る前に `git check-ignore -q .claude/worktrees/` で無視されているか確かめ、されていなければ次のとおりにする。
     - 無人(`--unattended`)では `.git/info/exclude` に書かない。worktree を作らず、リポジトリ本体で作業する。
     - 対話では、足すのは作業を始める前(基準コミット〈作業を始めた時点のコミット〉を控える前)に限る。足すか、人に確かめる。
   - 無人ループのイテレーションの worktree は、機構が作って自動で消すので、この方針の対象外。

## タスクの置き場の検査

対話は作業前、無人は環境の検査直後に [Issue 方式の契約](../do-task/references/github-issue.md) §1 で `task_store` を検査する。
- 不正な値は停止する。ファイル方式へ切り替えて続けない。
- `github-issue`、または権威参照ファイルが Issue を正本にする場合は、Issue 方式の契約 §6 で各 Phase を読み替える。ファイルの保存先は解決・作成しない。
- Issue 方式の `--unattended` は `task-store-unsupported` と理由を示し、対象選択・本文取得・書き込みより前に失敗扱いで停止する。発見のイテレーション・候補モードも使わない。

## 無人入口

親の保持値が1つでも渡された入口は、`DEV_WORKFLOW_ENV_STATE`・`DEV_WORKFLOW_ENV_SHA256`・`DEV_WORKFLOW_ENV_GUARD`・`DEV_WORKFLOW_ENV_GUARD_SHA256`・`DEV_WORKFLOW_LOOP_PLUGIN_ROOT` の5値を継承する。欠けていれば停止し、新しい控えに置き換えない。
下の固定本文で、`environment-guard.py` のコピー(値 `guard`)が保持したハッシュ値と同じかと、設定とスクリプトが控えたときと同じかを照合し、終了コード 0 のときだけコピー内の無人契約を読む。
親の保持値が全て無い単独入口だけは、現在の配布元の `scripts/environment-guard.py bootstrap --root <pluginルート> --output <外部の新規ディレクトリ> --inventory <有効plugin一覧JSON>` を `python3 -B` で一度実行する。
使用ホストの設定ファイル・設定ディレクトリ・skill/command の保存先も動的に解決し、`--setting`・`--settings-dir`・`--skills-dir` へ渡す。
返る `state`・`sha256`・`guard`・`guard_sha256`・`plugin` を保持し、同じ照合を行う。一覧はホストの正式な手段で確定した `installPath` 付き配列とし、取得不能なら失敗扱い。
以後の補助スクリプトの実行・文書読取は、毎回照合してからコピーを使う。詳細と、ship-task が呼ぶ skill へ引き継ぐことはコピー内の [references/unattended-mode.md](references/unattended-mode.md) §0 に従う。

固定本文はこの入口を信頼して読み込んだ時点の字面を保持し、別ファイルから読み直さない。下の4つの値だけを親または今回の `bootstrap` の保持値へ置き換える。本文への追加・変更はしない。
Python の隔離起動(`-I`)で作業ディレクトリ・`PYTHONPATH`・利用者の site(追加ライブラリの置き場)の同名モジュールを読まない。親ディレクトリと末尾をリンクを辿らず開き、通常ファイルを1 MiB・15秒以内で読み、保持したハッシュ値と一致した同じバイト列だけを実行する。拒否時は終了コード20で停止する。

<!-- environment-loader:begin -->
```bash
python3 -I -B -c 'import os,sys,stat,re,hashlib,json,signal

def load_guard(expected, path):
    if not re.fullmatch("[a-f0-9]{64}", expected):
        raise RuntimeError("hash")
    parts = path.split("/")
    if not path.startswith("/") or len(parts) > 129 or any(p in ("", ".", "..") for p in parts[1:]):
        raise RuntimeError("path")
    def expired(*unused):
        raise RuntimeError("timeout")
    def identity(st):
        return st.st_dev, st.st_ino, st.st_mode
    def version(st):
        return identity(st), st.st_size, st.st_mtime_ns, st.st_ctime_ns
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 15)
    fd = None
    try:
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        for name in parts[1:-1]:
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISDIR(before.st_mode):
                raise RuntimeError("directory")
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
            if identity(before) != identity(os.fstat(fd)):
                raise RuntimeError("directory changed")
        before = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_size > 1048576:
            raise RuntimeError("file")
        child = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            if version(before) != version(os.fstat(child)):
                raise RuntimeError("file changed")
            raw = b""
            while len(raw) < before.st_size:
                chunk = os.read(child, min(65536, before.st_size - len(raw)))
                if not chunk:
                    raise RuntimeError("short read")
                raw += chunk
            if os.read(child, 1) or version(before) != version(os.fstat(child)):
                raise RuntimeError("file changed")
            if version(before) != version(os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)):
                raise RuntimeError("path changed")
            if hashlib.sha256(raw).hexdigest() != expected:
                raise RuntimeError("hash mismatch")
            return raw
        finally:
            os.close(child)
    finally:
        if fd is not None:
            os.close(fd)
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

args = []
try:
    expected, path, *args = sys.argv[1:]
    raw = load_guard(expected, path)
    sys.argv = [path, *args]
    exec(compile(raw, path, "exec"), {"__name__":"__main__", "__file__":path})
except (Exception, SystemExit) as exc:
    if isinstance(exc, SystemExit) and exc.code in (0, None):
        raise
    if args[:1] == ["hook"]:
        print(json.dumps({"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"環境の保持値との照合に失敗"}}}))
        raise SystemExit(0)
    print("ERROR [environment-guard] 保持した検査用コピーを安全に実行できない", file=sys.stderr)
    raise SystemExit(20)
' '<guard_sha256>' '<guard>' verify --state '<state>' --expect-sha256 '<sha256>'
```
<!-- environment-loader:end -->

## オプション

| オプション | 内容 |
|---|---|
| (なし) | 設計 → 実装 → doc 同期 → PR まで全工程 |
| `--task=<タスク MD \| #番号 \| Issue URL>` | 既存の設計から始める。ファイル方式は管理ルート相対の `進行中_{名}.md` の通常ファイル。Issue 方式は `--task=#<番号>` または Issue の URL。Phase 1 を飛ばし、Phase 0 で作業ブランチを作ってから Phase 2 へ進む。`--design-only`・`--refactor`・`--compact`・`--light` とは併用できない(create-task のための引数。指定されたら停止する) |
| `--unattended` | 無人モード(無人ループの 1 回のイテレーション)。`--task` か `--discover` が必須。前提・人に確かめる場面ごとの扱いは [references/unattended-mode.md](references/unattended-mode.md) |
| `--discover=<発見元>` | 発見のイテレーション(無人ループの発見モードの 1 回分の実行)。発見元(改善の候補を見つける skill)の候補モードが書いた `候補_` だけを commit して PR を開く。`--unattended` と一緒にだけ受け付ける(無ければ停止する)。発見元の列・前提・併用しない引数・工程・照合・結末は [references/discover-mode.md](references/discover-mode.md) |
| `--design-only` | Phase 1 のみ(= /create-task 単体と同じ)。設計書を返して終了 |
| `--no-pr` | Phase 5 の push / PR 作成を行わない(ブランチ + commit まで。Phase 4.5 の取り込みもしない) |
| `--branch=<名前>` | 作業ブランチ名を明示(省略時は `task/{タスク名}`) |
| `--refactor [対象]` | /create-task の対象発見型リファクタモードで設計する |
| `--compact` | /create-task の短縮設計を要求する。起点で `--no-review` と profile のレビュー省略設定、`--light` と profile の影響調査省略設定を無効化して報告する。通常の `--light` 単独では影響範囲調査を省略できるが、compact の実行は通常形式へ戻っても維持する。/update-doc へ `--no-review` を渡さない |
| `--reviewers=1\|3` | /do-task のレビュアー数を指定 |
| `--runners=<名前,...>` | 外部 CLI レビュアー(オプトイン)を /create-task・/do-task・/update-doc へ透過。既定は内蔵のみ |

`--light` `--no-review` `--max-iter` など各スキル固有の引数は、そのまま該当工程へ透過的に渡す。
- 通常の `--light` は影響範囲調査だけを省略できる。
- `--compact` の実行では `--light` と profile の影響調査省略設定、`--no-review` と profile のレビュー省略設定を無効化し、通常形式へ戻っても維持する。後段の /update-doc へ `--no-review` を渡さない。

## Phase 0: 前提と作業ブランチ

**開始前の確認**: ファイルシステムで管理ルートを固定し、権威参照ファイルと必要な契約を読む。タスク名や `--task` の有無を待たない。
[../do-task/references/external-runners.md](../do-task/references/external-runners.md) §12-9 に従い、`python3 {do-task の}scripts/pending-implementation.py scan --cwd <管理ルート>` を実行する。
- 把握(understand-project を含む)・対象本文の採用・無人の前提の Git 調査・`git status`・ブランチ操作より前に行う。内蔵・非 Git・ファイルを持たないタスクでも省略しない。
- 0/`none`・0/`other-projects-only`(別プロジェクトの記録だけ。無人でも同じ)、または全候補への人の具体的な確認後の 0/`acknowledged` だけで続行する。10/11/2/20・不正 JSON・起動不能なら停止する。無人は失敗扱いとし、候補・タスク本文を変更しない。
  - 別プロジェクトの記録(take が記録の外に書く所属の印〈パスと番号だけのファイル〉で、別のプロジェクトと確かめた記録)は、会話の報告に記録の名前と `owner.top` を書く。
  - Issue・PR・commit・ログには、別プロジェクトの記録の件数と記録の名前だけを書く。パスは書かない(他のプロジェクトの名前やホームのパスを載せない)。
  - 止めたときの報告には、候補ごとの `reason` を書く。`overlap`・`overlap-unknown` は「機械は重なりを見つけた(確かめられなかった)」と分けて示す。
- 確認値は 2 つあり、人の答えで選ぶ。2 つを同時に渡さない(§12-9-5)。
  - 全候補が「今回と無関係」なら、`identity_sha256` を `PENDING_IDENTITY_SHA256` として控え、`--acknowledged-identities` へ渡す。
  - 1 件でも「以前の関連作業」なら、`list_sha256` を `PENDING_LIST_SHA256` として控え、`--acknowledged-list` へ渡す。
  - `reason` が `overlap` か `overlap-unknown` の候補が 1 件でもあれば、人が全候補を「今回と無関係」と答えても `list_sha256` を使う。
- do-task へ進むときは再走査させる。同じ会話・作業ディレクトリ・一覧への確認値だけを、どちらの値かを区別して引き継ぐ。新しい呼出しや別チャットで過去の確認を自動復元しない。
- 同じ実行の差戻しでは Phase 0 に戻さず、take 後や内蔵への引継ぎに走査を追加しない。親の無人ループが既に行った初期処理まで遡って止める保証はない。

1. **把握**: `.claude/grasp.md` は参照索引として確認し、毎回、現在の profile・権威参照ファイル・関連文書・設定・対象領域と依存先を読む。前回の把握状況を理由に省略しない(深化は /create-task の Phase 0 に任せる)
2. **profile 解決**: `.claude/project-profile.yml` から `root`・`quality`・`features` を得る(無ければ動的検出)
2′. **入口と無人の前提**(`--task` / `--unattended` / `--discover` のとき。手順 3 より前に、何も書き換えずに検査する):
   - `--task`: ファイル方式は、管理ルート相対の `進行中_{名}.md` の通常ファイルでなければ停止する(無人では失敗扱い)。Issue 方式は [Issue 方式の契約](../do-task/references/github-issue.md) §6 の形式と併用引数だけを検査する。
   - どちらも併用できない引数(オプション表)があれば停止する。Issue の対象リポジトリの確定と本文取得は手順3の事前検査後に行う。無人ではファイル方式だけを扱う。
   - `--discover`: `--unattended` が無ければ停止する(対話で発見するなら各発見元を直接呼ぶよう案内する)。
     - あれば、発見のイテレーションの前提(併用しない引数・状態ファイルの ignore・origin の URL・task_dir・同名の作業ブランチなど。一覧は references/discover-mode.md §4)を確かめ、1 つでも欠けたら失敗扱い(G3。ブランチを作らない)。
     - 以後の手順 3〜6 と Phase 1〜5 は、discover-mode.md の工程(公開の確認 → 工程 D1〜D3 → Phase 5)に差し替える
   - `--unattended`(`--discover` が無いとき): `--task` が無ければ失敗扱い。
     - `--branch` が無い・parent-child 構成でない(管理ルート = `root`)・開始時の HEAD(いま取り出しているブランチかコミット)がデフォルトブランチか detached HEAD〈コミットを直接取り出した状態〉(ローカルのデフォルトブランチの履歴の中)・メタ行がある・
     - タスク MD が git の追跡下にある・ローカルの git 設定のダイジェスト(`git-config-digest.py`)を算出できる・origin の URL(`origin-repo.py`)、を検査し、git 設定のダイジェストと origin の判定を控える値として保持する(一覧・順序と理由は references/unattended-mode.md §1)。
     - 1 つでも欠けたら失敗扱い(G3。ブランチを作らない)。
     - 最後に本文ダイジェスト(本文から計算した短い値。本文が変わると値も変わる) R を `python3 {create-task の}scripts/task-digest.py <タスク MD>` で算出して保持する(終了コード 0 以外は失敗扱い)。
     - 以後、イテレーションの中で控える値(同 §7)を失ったら失敗扱い(G4)
3. **作業ツリーの清潔性**: do-task の Phase 0 の 3 と同じ字面の `git status`(安全用のオプション・`--no-literal-pathspecs`・`--porcelain=v1`・`--untracked-files=normal`・`--ignore-submodules=dirty`・状態ファイルを外す 4 つの pathspec)で確認する。
   - 無関係な未コミット変更が**あるときだけ**、PR にそれが混ざる旨を警告して続行可否を確認する(停止条件のまとめの表の行に当たるので、このときは必ず確認する。無ければ確認せずに進む)。無人では確認せず失敗扱い(S1)
   - 安全な事前検査後、ブランチ判定・設計・実装前に今回の開始時 `S` を一度保持し、do-task へ渡す。取得と基準 `B` の区別は [base-commit.md](../do-task/references/base-commit.md) に従う。
   - 既存作業ブランチの再利用では作成時の OID(コミットを指すハッシュ値)を要求せず `not-recorded` とする。今回作成して報告した OID だけを任意のブランチ出典として追加する。
   - 承認済み再開は `resume-invocation` とし、以前から保持した追加指定も減らさない。親環境の5値の引継ぎは変更しない。
   - Issue 方式は安全な事前検査後、手順4のブランチ作成より前に `preflight` を通す。`--task` があれば `snapshot --for-execution` で本文を取得する。無ければ新規 Issue の取得は Phase 1 の作成後に行う(Issue 方式の契約 §6)。
   - `--no-pr`・`--design-only` を除き、`preflight` の直後・ブランチ作成の前に、公開するルートの `origin-repo.py` の `repo` と Issue の `repo` を比べる。不一致・算出不能なら PR を作れない理由を示し、止めるか `--no-pr` で続けるかを質問で確かめる。
   - 他人が作った Issue では、開始時・基準行の更新後の最初の依頼前・更新後の差し戻し(相手に返して、やり直してもらうこと)で、最大 `2 + N` 回の確認が要ると予告する。最後のチェック更新後と `finalize` 適用後を含む追加の再取得も、未承認の本文ごとに1回増える(Issue 方式の契約 §5〜6)。
4. **作業ブランチ**: 現在のブランチを `git symbolic-ref --quiet HEAD` で見る(終了コード 1 = detached HEAD。detached HEAD では `git branch --show-current` が空になり、名前の照合では決まらない)。
   - `DEF_REF`・`DEF_NAME` は [../do-task/references/base-commit.md](../do-task/references/base-commit.md) と同じ手順で求める(`refs/remotes/origin/HEAD` → `refs/heads/main` → `refs/heads/master`)。
   - **デフォルトブランチにいるかは、現在のブランチ名(`git branch --show-current`)で判定する**(従来と同じ):
   - `refs/remotes/origin/HEAD` を解決できたら(`git symbolic-ref --quiet refs/remotes/origin/HEAD`)、その名前(`DEF_NAME`)との一致だけで判定する。解決できなければ、`main` / `master` のどちらかであれば「いる」とする
   - (origin/HEAD が無く main と master が両方あるリポジトリで、master の上を作業ブランチと取り違えないため)。
   - `DEF_REF`・`DEF_NAME` は、この判定のほか、下の起点の確認・一覧の算出に使う。
   - これらの git 呼び出しの安全用のオプションも base-commit.md と同じ
   - `--branch` がある → 現在のブランチに関わらず、**ここで**その名前で作成して切り替える(`git switch -c <名前>`。従来どおり。無人は 2′ で `--branch` を禁じている)
   - `--branch` が無く、デフォルトブランチか detached HEAD にいる → 作業ブランチ `task/{タスク名}` を作る(`git switch -c task/{タスク名}`。無人では `git switch --no-track -c <作業ブランチ>` — 理由は references/unattended-mode.md §7)。
     - `--task` のときはタスク名(ファイル名の `{名}`、Issue 方式では `issue-<番号>`)が決まっているので、**ここで作る**(Phase 2 より前)。それ以外は Phase 1 の後に作るので、ここでは判定だけ行う
   - `--branch` が無く、既に作業ブランチにいる → そのまま使う(新規作成しない。`--task` のときも同じ)。無人では 2′ で失敗扱い済み
   - 作れなければ停止する(同名のブランチがある等。無人では失敗扱い)
   - **作ったら、次の 4 項目を報告に残す**(/do-task の新規着手の条件 ⑤ の例外が読む — base-commit.md): ブランチ名 /
     - 作成時の HEAD の sha(コミットのハッシュ値)/
     - 起点の確認(その sha がローカルのデフォルトブランチの履歴の中にあるか。`git rev-list --count refs/heads/<DEF_NAME>..<sha>` が終了コード 0 で `0` を出せば「中にある」) /
     - 起点が中にあるときだけ、`git rev-list refs/remotes/origin/<DEF_NAME>..<sha>` の一覧(レビュー差分の外で PR に入る commit。PR の取り込み先(base)のリモート追跡ブランチと比べる。`refs/remotes/origin/<DEF_NAME>` が無ければ、比べられないことを報告する)
   - **git 設定のダイジェスト**: 作業ブランチへ切り替えた直後(Phase 1 の後に作るときは、そのとき。どちらも実装の前)に、references/integration.md §3 の「git 設定の照合」のとおり、初めの値を控える(push・PR をしない実行では控えない)。
     - Phase 4.5 の取り込みと Phase 5 の公開の直前に、そのつど初めの値と照らし、出た値を `<控える値>` に入れて `--config-digest` で渡す。実装の後に初めの値を取り直さない(無人の控え方は 2′ のまま)。
   - **一覧の確認(S8)**: 一覧が空でなければ、base-commit.md の代替基準の候補の提示と同じ形式(`git log --no-show-signature --no-decorate --format='%H %s'`。同じ置換と上限)で示し、続行するかを確かめる。
     - 「続行しない」なら停止する。ブランチは残し、手動の再開(/do-task で基準を指定する、またはブランチを消して先行する commit を整理してからやり直す)と、このブランチには条件 ⑤ の例外を当てないことを報告に残す。
     - 無人では確かめず、報告と PR 本文に載せて続ける。
     - 起点の確認に失敗したときは一覧を出さない(do-task の『基準不明』の提示に任せ、同じ commit について 2 回問わない)
5. リモートと `gh` の有無を先に確認しておく(`git remote` / `gh auth status`)。
   - Issue 方式では Issue 方式の契約 §6 の `preflight` が必須。不在・未認証・権限不足なら開始前に停止する。以下の「Phase 5 で push・PR をしない」はファイル方式だけ。
   - 無い場合は Phase 5 で push・PR をせず、手で実行するコマンド列を示すこと(無人では結末 `縮退`)を**この時点で報告**する(最後まで走ってから「PR を作れません」と言わない)。
   - 無人のタスクのイテレーションでは、2′ で保持した origin の判定の `repo` が null なら、結末が `縮退` になる(push もしない)ことも、この時点で報告する(`gh repo view` による PR の作成先の確かめは Phase 5 で行う)
6. **外部実装委託(作業を別の AI に任せること)の担当を先に確かめる**: profile によって実装の委託先が外部に解決される場合に、担当を確かめる。保存した選択の値は、外部に解決されるかを問わず先に読む(次の箇条)
   - 無人のときを除き、下の ① より前に `python3 {do-task の}scripts/implementer-choice.py status` を呼ぶ。返った値を、書き換えの見つけ方の起点(後で保存ファイルが書き換えられたかを比べる元の値。external-runners.md §12-10-7)として覚え、do-task へ引き継ぐ。
     - 宣言が無ければ `--runner` を付けない。Issue 方式・parent-child・git でないときも呼ぶ。Phase 5 の完了の報告の前にも比べる(external-runners.md §12-10-7)。
   - Issue 方式はファイルを持たないタスクなので、承認を求めず内蔵の実装担当を使う([Issue 方式の契約](../do-task/references/github-issue.md) §5)。以下はファイル方式だけ。
   - (解決順・parent-child で内蔵に切り替えること・提示内容・保存と聞き直しの規則はすべて /do-task の Phase 0・Phase 3 と [../do-task/references/external-runners.md](../do-task/references/external-runners.md) §12・§12-10 に従う)、
   - **聞くことが要るときだけ、Phase 3 まで待たずにこの時点で聞く**(原則 2「既定は走り切る」を保つため、工程の途中で承認待ちにしない)。次の順に進める。
     - ① その時点で分かるもの(無人・Issue 方式・parent-child・git でない)を先に当てる。次に §12-10 の判定の順の 2(セッションの中の最後の指定・`status`)を当てる。内蔵に決まれば内蔵で走り、ここで終わる。
     - ② `bash {do-task の}scripts/reviews-dir.sh ensure --root <管理ルート>`。0 以外なら Phase 0 では聞かず、do-task の Phase 3 の扱いに任せる。
     - ③ リポジトリの外の一時ファイルに固定の 1 行を書いて `--prompt-file` に渡し、`implement-agent.sh --dry-run` を流す(`--runner`・`--cwd`・`--model` は do-task と同じ値)。0 以外なら ② と同じく任せる。
     - ④ `implementer-choice.py secret-set`(失敗なら `unknown`)→ 長い形の `status` → §12-10 の判定の順の 5・6。質問したときは、`record` と、セッションの中の指定と承認で覚える。
   - Phase 3 の /do-task は判定の順をやり直し、同じ `tuple_sha256` なら聞かないので、**同じ承認を 2 回求めない**。
   - **承認が得られなくても停止しない** — 内蔵 implementer で走り切り、その旨を報告する(停止条件には加えない)。
   - **先取りした承認は、/do-task の Phase 3 の外部の手順の手順 1(承認より先に判定する縮退)で内蔵に切り替えたとき(条件 A: タスク MD がファイルでない・git でない・条件 B: 最後に承認した一覧にフィルター(Git の読み書きの変換)がある — external-runners.md §12-1)は使わず、そのことを報告する**
   - (先取りの承認は /do-task の事前検査より先にあるので、承認を取った後にこの切り替えに当たることがある)。
   - **このための引数は設けない**(承認は発話でのみ行う)。
   - 無人では承認を求めず、保存した選択も読まず、内蔵 implementer で走り、そのことを報告する(S2)

## Phase 1: 設計(/create-task)

`--task` のときは実行せず、Phase 2 へ進む(S3)。

`--discover` のときは実行しない(references/discover-mode.md の工程 D1 で、発見元の候補モードを呼ぶ)。

`--refactor` や `--light` 等の引数を渡して **/create-task をそのまま実行**する。ファイル方式の生成物は解決した保存先の `進行中_{タスク名}.md`。
Issue 方式は設計を Issue 本文へ書き、返された `repo`・番号・URL を保持する。既定のブランチ名は `task/issue-<番号>`。以下のパス保持・改名の手順はファイル方式だけ。

- 設計に必要な情報が不足している場合は、/create-task の規定どおり **質問で確認する**(推測で埋めない)
- Phase 0 の 4 でまだ作っていない(デフォルトブランチか detached HEAD にいた)ときは、タスク名が確定したら作業ブランチを作成・切り替え(`git switch -c task/{タスク名}`)、Phase 0 の 4 の 4 項目の報告と一覧の確認(S8)を行う
- /create-task が返した**実際のタスク MD パス**を保持し、以降の /do-task・/update-doc・commit・PR に同じパスを渡す。
  - 保存先を推測・再構築しない([../create-task/references/task-directory.md](../create-task/references/task-directory.md))。
  - `--task` のときは、渡されたパスを同じように扱う。
  - 改名の後(/do-task の `完了_`、無人の保留の `保留_`)は、同じディレクトリの改名後のパスを使う(旧いパスは commit の後の照合で読めない)
- /create-task が「複数タスクへの分割」を提案した場合は、**一気通貫を中止して分割案を報告する**(このスキルは 1 タスク 1 PR を単位にする)

## Phase 2: 続行判定ゲート(唯一の自動停止判断)

設計書とその完了報告を機械的に検査し、**実装に進めるかを判定する**。以下のいずれかに該当したら Phase 3 へ進まず、設計書を成果物として返して終了する(理由と、判断に必要な情報を添える)。

Issue 方式は [Issue 方式の契約](../do-task/references/github-issue.md) §6 に従い、再取得した本文で6条件を判定する。
承認済みの `task_digest` を R として保持する。行なし・`本文` なし・算出不能も停止する。下の6の「報告して続行」はファイル方式だけ。
`task_store: github-issue` はヘッダのステータス行もちょうど1つ必要。欠落・重複なら実装前に設計の修正を案内する。権威参照ファイルによる Issue 運用では必須にしない(同 §6)。

1. **要件不明の残存**: タスク MD に `grep -nE '未確定|要確認|要ヒアリング|TBD|ユーザー確認待ち|いずれか(を)?選択'` がヒットし、それが**実装の分岐を左右する**もの(仕様・値・対象範囲・期待挙動)である
   - 「実装時に判断」レベル(命名・内部構造・ログ文言など、どちらでも要件を満たす選択)は停止理由にしない
2. **needs-user の残存**: タスク MD の追加修正記録の節の中の最後の設計レビューの行で、needs-user が `なし` でない(行の書式・節の範囲・照合パターンは [../create-task/references/task-template.md](../create-task/references/task-template.md) の記法の規約が正本)
3. **完了条件が検証不能**: 完了条件が「① 操作 ② 期待される観察結果」の実行可能な手順になっておらず、実動確認の可否を判定できない
4. **前提タスク未完**: タスク MD の概要に「依存: 完了_X の後」があり、その依存が未完了
5. **設計の独立レビュー未完了**: 追加修正記録の節の中の最後の設計レビューの行が無い、または判定が `APPROVED` でない(`未収束` / `未完了`)。行は照合パターンで探し、節の外(本文の例など)の行は拾わない。`.claude/reviews/` のログには頼らない(別の worktree・別の PC には無い — design §5-18 ①)
6. **本文の照合**: 最後の設計レビューの行の `本文`(取り出しのパターンは記法の規約)と、現在の本文ダイジェスト(`python3 {create-task の}scripts/task-digest.py <タスク MD>`)が一致しない(承認の後に本文、またはステータス・基準コミット・無人実行以外のヘッダの行が変わった)。
   - 行に `本文` が無い(v4.5.0 の書式)・`本文: 算出不能`・現在の値を算出できない(構造・スクリプトや Python が無い)ときは、その旨を報告して続行する

判定結果(続行 / 停止 + 該当項目の番号と名前)を**必ず報告に残す**。停止時は「この情報が決まれば /ship-task を再開できる」形で不明点を列挙し、`/do-task {実際のタスクMDパス}` からの手動再開の導線も示す。
Issue 方式の停止報告は、タスク MD のパスの代わりに Issue の URL と `/do-task --issue=<番号>` を示す。

**無人では**、6 は R と照合する。1〜6 のどれかに当たったら保留にする(S4。1 は「実装の分岐を左右しない」と言い切れないヒットも保留にする。6 は `本文` が無い・`算出不能` のときも保留)。保留の手順は references/unattended-mode.md §5。

`--design-only` の場合はこの Phase を実行せず、設計書を返して終了する。

`--discover` のときはこの Phase を実行しない(`候補_` は設計の手前。設計と設計レビューは、採用の後の /create-task で行う)。

## Phase 3: 実装(/do-task)

`--discover` のときは実行しない(実装は、採用の後の /do-task で行う)。

ファイル方式は実際のタスク MD パスを対象に **/do-task を実行**する(`--reviewers` / `--runners` 等は透過。無人では `--unattended` も渡す)。ブランチは作成済みのため `--branch` は渡さない。
Issue 方式は `/do-task --issue=<番号>` を実行し、保持した対象・R を渡す。完了記録の書き込みと再取得に失敗したら、ステージ(commit する変更を選んで載せること)・commit・文書同期へ進まない(Issue 方式の契約 §6)。

/do-task が以下で終わった場合は **Phase 4 へ進まず停止**する(実装 commit だけ残し、PR は作らない)。無人では、停止時に実装 commit だけ残すことはしない。do-task が返した分類に従い、保留か失敗扱いにする(S5):

- 品質ゲートが赤のまま
- スコープ縮小を検出して差し戻しが解決しない
- レビューが未収束(全 reviewer〈変更を確かめる AI〉 APPROVED に達していない)。`--max-iter` 到達はそれ自体が停止理由ではなく判断を仰ぐ点であり、未収束のまま先へ進まないことだけがここでの判断(design §5-10)
- 実動確認が「結果待ち」(ユーザーの対応を待っている)
- /do-task の Phase 7 の完了処理を終えていない(`完了_{タスク名}.md` が既に在って改名を停止した等)

**commit(実装分)**: /do-task 完了後、レビュー済みの変更を 1 commit にまとめる。Issue 方式はソース変更だけ。タスク MD を作らず、取得本文・JSON もステージしない。
ファイル方式だけはタスク MD(`完了_` へのリネームを含む)も含め、次のステージと旧パスの削除を行う。
- **タスク MD のステージ**(上の停止条件に該当して改名が行われていないときは、タスク MD をステージしない — `完了_{タスク名}.md` が在っても、それは今回のタスクのものではない): `git add -- ':(literal)<完了_ のパス>'` を行う。
- **終了コード 0 以外で終わったら**(保存先かその祖先ディレクトリが ignore 済み・sparse-checkout の定義外・commit 先のリポジトリの外 など)`git add -f` や `--sparse` で押し込まず、旧パスにも触れず、git のエラー出力を添えて「タスク MD を commit に含められなかった」と報告して続ける
- (`git mv` で改名済みだった分は既にインデックス(ステージした内容を置く所)に載っていて commit に入る)。
- **終了コード 0 なら**続けて、`進行中_` の旧パスが作業ツリーに無ければ(`[ ! -e ] && [ ! -L ]`)`git rm --cached --ignore-unmatch -- ':(literal)<進行中_ の旧パス>'` も行う
- (`:(literal)` を欠くと、グロブ文字を含むタスク名が別のタスク MD に一致して巻き込む。
- `git rm --cached` は、/do-task が `mv` で改名した追跡済みファイルの旧パスをインデックスから外すためで、`git mv` 済みや未追跡なら何もしない。タスク MD は、未追跡だった場合は新規追加として、追跡済みだった場合はリネームとして commit に入る)。
- 状態ファイル(do-task の Phase 0 の 3 が外す 4 つ)はステージしない。
- commit の直前に `git --no-literal-pathspecs diff --cached --name-only --no-relative -- ':(top,glob)**/[.]claude/reviews/**' ':(top,glob)**/[.]claude/grasp.md' ':(top,glob)**/[.]claude/settings.local.json' ':(top,glob)**/[.]claude/.understand-project-done'`(安全用のオプションつき)でインデックスを見て、出たら PR に入る旨を示して、外す(出た各パスをそのまま `git --no-literal-pathspecs restore --staged -- ':(top,literal)<パス>'` に入れて。安全用のオプションつき)か残すかを確認する。
- `git commit -a`・パスを渡す `git commit` は使わず、ステージを終えたインデックスを commit する(無人では、下の「無人のイテレーションの commit と停止」の照合に従う)。
- **review/commit 照合**: [review-protocol.md](../do-task/references/review-protocol.md) の順序で直接検証結果と reviewer 返答を `attest` し、根拠のハッシュ値を保持する。
  最後のタスク MD は `finalize` の期待バイトで更新する。ステージ前は `verify --mode pre-stage`、ステージ後と commit 直前は `--mode stage`、commit 後は `--mode commit` を通す。
  タスクの状態を移すとき(`--task-transition`)は、期待バイトと、外部に保持した根拠のハッシュ値をすべての照合に渡す。不一致・保持値欠落では commit・公開しない。
- Issue 方式は Issue 方式の契約 §6 の外部本文経路を使う。各入口で再取得した本文と生本文の保持値を渡し、commit 後も R と期待本文を比較する。タスク MD を commit 内から読む処理に代用しない。
- メッセージ規約はこのリポジトリの `git log --oneline -20` から推定して合わせる(Conventional Commits を使っていればそれに従う)。
- 無人では、ステージする集合を references/unattended-mode.md §5 の「無人の実装 commit・doc commit の集合」にし、下の「無人のイテレーションの commit と停止」の照合を通す。

## Phase 4: ドキュメント同期(/update-doc --task)

`--discover` のときは実行しない。

文書を変更する前に、完了したタスクで doc 用の新しい `review-guard.py start` を取り、開始のハッシュ値を保持する。

ファイル方式は同じディレクトリで完了名へ変わった実際のタスク MD を入力に **/update-doc --task={実際の完了タスクMDパス} を実行**する(要件タグ昇格・ADR 追記・図・索引まで。`--runners` は透過。無人では `--unattended` も渡す)。
Issue 方式は完了本文を取り直して検査し、doc 用の別 `start` を取ってから `/update-doc --task=#<番号>` を実行する。Issue 方式の契約 §6〜7 に従い、R と実装の検証済み生本文の保持値を引き継ぐ。

- 更新の事前確認は自動続行のため `--yes` を渡す(内容は commit として差分に残り、PR で確認できる)
- **commit(doc 分)**: doc / メモリの変更を実装とは別 commit にする(レビュー時に実装差分と分けて読めるようにする)。状態ファイルの扱いは実装 commit と同じ。無人では、照合は実装 commit と同じ。集合は references/unattended-mode.md §5 の doc commit の定義(update-doc が変えたファイル)
- /update-doc の報告の `レビュー判定:` の行が `APPROVED` でない(`未収束`・`未完了`。無人の「未承認」)か、その行が無いなら Phase 5 へ進まず停止する。通常の `needs-user` は従来どおり PR 本文の残課題へ転記する。無人では失敗扱い(S6。`完了_` への改名後の停止は保留にしない)
- 文書変更後は、doc 用の開始の状態の記録(`review-guard.py` の保存)から `take --phase doc`→スナップショット→`seal`→レビュー→`run-checks`→`attest` を行う。
  タスクの改名なしで、doc のステージと commit を照合する。実装の状態の記録は流用しない。詳細は `review-protocol.md` の「文書、保留、公開」。

## Phase 4.5: 取り込みと品質ゲートの流し直し

対話で PR を開く実行だけ行う。`--unattended`・`--discover`・`--no-pr`、Phase 0 の 5 で push・PR をしないと決めたとき、parent-child の構成では行わない。
- 行わないときに節があれば、節の手順は行えない手順として扱う。対話ではこの枠の 7 のとおり PR を開かずに止める([references/integration.md](references/integration.md) §2)。
- 行わない理由を報告に書く。無人のタスクのイテレーションは PR 本文にも書く(節があれば、PR の前の手順を行っていないことも)。
- 手順・判定・PR 本文に書くことの正本は [references/integration.md](references/integration.md)。各項の末尾の括弧は、その §3 の手順の番号。
- 作業ブランチへ取り込み先を merge するのは、この Phase だけ。取り込み先への merge はしない(原則 5)。
- この Phase で起動した implementer とレビュアーは、P(この Phase の手順 5 で、レビューの後に作る commit)の後に閉じる。
  - この Phase で止まるとき(未収束・品質ゲートが赤など)も閉じる。
  - 判断を仰ぐ点で人の答えを待つ間と、無人では閉じない([review-protocol.md](../do-task/references/review-protocol.md) の「反復の終了条件とセーフティ」。決まりと手段は解決表〈役割の名前を、実際に使う AI の仕組みに対応づける表〉の軸 11)。

1. 公開するルートで `origin-repo.py` の判定を取って保持する。`repo` が null なら行わない(手順 0)。
2. 最後の commit の状態の記録で `verify --mode commit` と `pr-evidence` を行い、出力と、その commit の SHA(D)を保持する(手順 1)。
3. 取り込み先の最新(B)を fetch して、作業ブランチへ merge する(rebase は使わない。手順 2)。
   - `python3 {ship-task の}scripts/integrate-guard.py merge --dir=<管理ルート> --branch=<作業ブランチ> --reviewed-sha=<D> --base=<デフォルトブランチ> --repo=<repo> --config-digest=<控える値> --exclude-ere=<ERE>`
   - `up-to-date` と `merged`(作業の差分が変わらず、取り込みの commit M を作った)は、この枠の 5 へ進む。
   - 終了コード 1・2・4 は止める(事前検査で承認が要るもの〈filter など〉が見つかったとき・機密の除外に当たるファイルを両方が変えたときを含む)。
4. `needs-review`(衝突した・取り込むと作業の差分が変わる)では、理由が `conflict` のときは内蔵の implementer に衝突を解かせ、`integrate-guard.py stage-resolved` を通す。どの理由でも `integrate-guard.py commit` で M を作る(手順 3)。
   - 印の無い衝突と、解けないときは止める。M は、この枠の 5 でレビューし直す。
5. 取り込んだ後の作業ツリーから、権威参照ファイルの見出しが「PR の前の手順」の節を読み、節の手順を書かれた順に行う。M がある・節がファイルを変えるか検査のコマンドを持つ・新しい機密の glob が足された、のどれかのときは、先に HEAD で新しい状態の記録を取り、後で `take --phase doc` を取る(手順 4〜10)。
   - 節の、リポジトリの履歴を読む確かめは、取り込みの結果(`up-to-date` を含む)を問わず流す。落ちたら公開しない。レビューを求める終了コードを返したら、状態の記録を取ってレビューへ進む。
   - 節のファイルの変更と、レビューの指摘の修正は、内蔵の implementer に任せる。
   - この枠の 4(`needs-review`)を通ったとき・節がファイルを変えたとき・節の確かめが求めるときは、1 回のレビューにまとめる。未収束は止める。
   - 取り込み先から見た作業の差分の全体は、`needs-review` か節の確かめが求めるときだけ足す(手順 8)。
   - 品質ゲートは、取り込んだ後の設定から解決し直して全件流す。赤は止める。レビューをしたときは 1 commit(P。変わったファイルが無ければ `--allow-empty`)にする。
   - 節の、リポジトリの履歴を読む確かめは、作業ツリーで行う(レビュー済みの SHA には D を渡す)。
6. Phase 5 で公開する SHA は、P があれば P、無く M があれば M、どちらも無ければ D(手順 11)。
7. 節に、このスキルが行えない手順(人が行う手順)が残るときは、Phase 5 へ進まずに止める。人が行う手順と、公開に要る値を報告する(手順 12)。

## Phase 5: PR 作成

`--discover` のときは、下の 1〜3 の代わりに、references/discover-mode.md §7・§8 の照合 → push → PR(push 先に結び付けた `-R` つき)で行う。PR 本文・結末を `縮退` にする条件も同 §8。

Issue 方式は Issue 方式の契約 §6 に従い、公開直前に本文と R・生本文の保持値を再比較する。公開用の `repo` と保持した Issue の `repo` が同じと確かめてから `publish-guard.py` へ渡す。不一致なら push 前に止める。

1. push 先を origin の判定から固定し、Phase 4.5 で決めた公開する SHA(行わないときは保持したレビュー済み SHA)を、references/integration.md §7 の push の直前の照合の後に `publish-guard.py` へ渡す。
   - Phase 4.5 を行ったときの origin の判定は、references/integration.md §3 の手順 0 で保持したものを使う(行わないときは今のまま)。
   - 対話は、直前に references/integration.md §3 の「git 設定の照合」を行い、出た値を `--config-digest` に渡す(Phase 4.5 を行わないときも)。`--set-upstream` も付け、SHA を完全に指定した push と、リモートの SHA の照合の後にだけ既存の `-u` 相当の追跡設定を記録する。
2. `publish-guard.py` がレビュー済み本文を安全に一度だけ読み、`gh pr create -R {repo} --base {デフォルトブランチ} --head {ブランチ名} --body-file -` の stdin(標準入力)へ渡す。
   作成後は `gh api --hostname <host> repos/<owner>/<repo>/pulls/<番号>` でリポジトリ・PR の元(head)・取り込み先(base)・SHA を照合してから成功にする(下書き〈draft〉にしない。レビュアー・アサインは付けない)。
   - `Git の設定が公開の間に変わった(送信は済んでいる)` で止まったら、push は済んでいて PR は無い。人が設定を確かめるまで続けない。
   - 本文はファイルで渡さない(snap 版の gh は `/tmp` と隠しディレクトリを読めない)。
   - `publish-guard.py` は `reviews` 下の非 symlink の通常ファイルを自分で一度だけ読み、stdin に渡す。対話と無人の本文経路は同じで、どちらも `-R` を固定する。
3. PR 本文は作成前に用意し、次を含める。目的・スコープはタスク本文から、検証とレビューは直接取得して保持した根拠だけから作る:
   - **概要**: タスクの目的とスコープ
   - **変更内容**: 変更ファイル一覧(実装 / doc を分けて)
   - **各工程の結果**: 実行した skill 名と結果(反復回数・判定)
   - **続行判定の結果**: Phase 2 の続行 / 停止と根拠
   - **完了条件と確認結果**: タスク本文の確認手順と、/do-task の Phase 5.5 で実際に観察した事実(「実施不能」の確認手順は、その旨と理由を書き、手順を残課題へ転記する)
   - **書式・型・テスト・ビルドの自動の検査**: 実行したコマンドと結果
   - **実装を受け持った AI**: モデルの名前と版(内蔵は自己申告の値で、無ければ起動時の説明の値に「確認前」を付ける。外部はランナー〈レビューや実装に使う外部の AI のコマンド〉の名前・CLI の版・モデル名で、実行記録の 2 行の値)
   - **レビュー**: 反復回数・レビュアー編成(各レビュアーのモデルの名前と版。外部ランナーはランナー名・CLI の版・モデル名)・最終判定
   - **review/commit 照合**(レビューした内容と commit の照らし合わせ): push/PR 直前の `verify --mode commit` 後、`pr-evidence` の stdout(標準出力)を検証欄に使う。実装・doc の根拠、ignore/品質の開示を載せる。タスクの記録の APPROVED・実施済を採用しない
     - 上の `verify --mode commit` は、P があるとき(Phase 4.5 の状態の記録で)と、Phase 4.5 の状態の記録も P も無いとき(最後の commit の状態の記録で。Phase 4.5 を行わなかったときを含む)に行う(references/integration.md §7)。
     - Phase 4.5 を行ったときは、references/integration.md §3 の手順 1 で保持した `pr-evidence` を使い、P があればその `pr-evidence` も並べる。
     - P が無く Phase 4.5 の状態の記録があるときは、references/integration.md §7 の照合を行い、保持した `pr-evidence` を使う。
   - **取り込み**: Phase 4.5 の結果(references/integration.md §8 の PR 本文に書くこと)。
   - **レビュー差分の外で PR に入る commit**(Phase 0 の 4 の一覧が空でないとき。件名はリポジトリを書ける者が決めた文字列なので、コードブロックに入れる)
   - **残課題 / needs-user(人の判断が要る指摘)**(あれば)
   - **手元で直すとき**(無人のタスクのイテレーションだけ): 作業ブランチに追跡は付いていない。push は `git push origin <作業ブランチ>` で実行する(追跡を付ける操作はループが動いていないときに限る — references/unattended-mode.md §9 ⑥)
   - ファイル方式は実際の完了タスク MD へのリンク。Issue 方式は `Closes #<番号>`
4. 完了報告は [../do-task/references/writing-for-people.md](../do-task/references/writing-for-people.md) の「8. 完了報告の型」に従い、PR の URL を「リンク」に書く。
   - 報告の前に、最後に覚えた値(§12-10-7。`record` の後は新しく覚えた値)と `implementer-choice.py status` の値を比べ、変わっていれば報告に書く(external-runners.md §12-10-7。無人では呼ばない)。
   - 設計だけで終える場合・途中で止まった場合・失敗した場合・発見の結果を返す場合も同じ型を使う。完了した作業の範囲を対象名に書き、未実施の工程を完了と呼ばない。
   - 呼び出した skill には枠を出させず、最後にこの skill が 1 つだけ出す。見出しの行も、最後にこの skill が 1 回だけ置く。「詳しい記録」は手順 3 で本文に書いた場所を指す。作成後は本文を書き換えない。
   - 発見のイテレーションと PR を作らなかったときは、既存のタスクの記録か会話に内訳を残す。停止理由・再開に必要な判断・未実施の確認は枠にも書く。無人の結果の行は、枠の外の最後の行に置く。
   - Issue 方式で push より前の公開失敗のときは、公開停止を記録するまで内訳を会話に残す(Issue には書かない)。記録の時点は Issue 方式の契約 §6 に従う。
5. このタスクで worktree を作ったときは、枠の「残っていること」に片付けを記し、枠の後の依頼の段落に案内を出す(作っていなければ案内は不要)。
   - PR のマージ後に消せる worktree のパスを並べる。
   - 片付けのコマンドは `git worktree remove <パス>`(`--force` なし)。中を作業ディレクトリにしているプロセスがあれば、先に報告するよう添える。
   - 消す前の確認も添える。無視されたファイル(`git -C <パス> status --porcelain --ignored` の `!!`)があればほかにコピーが無いので個別に確かめる。プロセスがあれば消さない。
   - これらの確かめを含めて棚卸しするのが /cleanup である、と案内する。
   - 無人の結果の行(`無人のイテレーションの結果: …`。unattended-mode.md §2)の書式は変えず、案内は結果の行より前に置く。

**無人のタスクのイテレーション**では、1・2 を次の順に行う(条件・照合の正本は references/unattended-mode.md §2・§7):
- PR の前の確かめ(origin が無い・`--no-pr` なら push も PR もしない。origin の判定の `repo` が null か、`gh repo view '<repo>' --json name -q .name` が終了コード 0 でなければ、push も PR もせずに結末 `縮退`)→
- push の直前の照合 →
- `python3 {ship-task の}scripts/publish-guard.py --dir=<管理ルート> --sha=<保持したレビュー済み SHA> --branch=<作業ブランチ> --repo=<repo> --base=<デフォルトブランチ> --config-digest=<控える値> --body-file=.claude/reviews/<名> --title='<タスク名>'` (`<repo>` は origin の判定の `repo`)。`publish-guard.py` は、SHA を完全に指定した refspec の push、リモートの SHA、作成した PR の URL・番号・元(head)・取り込み先(base)を順に照合する。無人では `--set-upstream` を付けない

**push・PR をしないとき**: `gh` が無い / 未認証 / リモートが無い場合は push・PR を行わず、ブランチと commit を残して「手動で実行するコマンド列」を提示する(黙って飛ばさない)。
- `--no-pr` のときも同様にコマンド列だけ示す。
- 無人では結末 `縮退` で終える。
- 無人のタスクのイテレーションでは、PR の作成先を確かめられない(`repo` が null・`gh repo view` が通らない)ときも同じく push・PR を行わず、結末 `縮退` で終える。
- `gh repo view` が許可の仲介(無人の実行で、操作を許すかをその場で判定する仕組み)に拒否されたとき(G1)と、push・PR 作成の失敗・拒否は失敗扱い(S7)。

## 無人のイテレーションの commit と停止(`--unattended` のとき)

- **commit の照合**(実装 commit・doc commit・保留の commit のすべて): 手順の最初(ステージの前)に、git 設定のダイジェストを `--expect` で照らす。
  - 直前に、本文ダイジェストを R と照合する。あわせて、現在のブランチ(`git symbolic-ref --quiet HEAD`)= 作業ブランチ・HEAD = 最後に知る HEAD・インデックスに除外対象が無いことを確かめ、ステージを終えたインデックスのツリーを `git write-tree` で控える。
  - commit のコマンドは、git 設定のダイジェストの `--expect` と `&&` でつないだ 1 行で実行する。
  - 直後に、`HEAD^{tree}` = 控えたツリー・`git -C <管理ルート> show HEAD:./<タスク MD の管理ルート相対パス> | python3 {create-task の}scripts/task-digest.py -` = R・現在のブランチ = 作業ブランチを確かめ、最後に知る HEAD を更新する。
  - 照合するタスク MD のパスは commit の後のパス(実装 commit・doc commit は `完了_`、保留の commit は `保留_`)。
  - push の直前には、git 設定のダイジェスト(単独の `--expect`)と origin の判定(`origin-repo.py` の再実行)を照らし、`refs/heads/<作業ブランチ>` = 最後に知る HEAD と、現在のブランチ = 作業ブランチを確かめる(push は Phase 5 の `--expect` つきの 1 行)。
  - どれかに通らなければ失敗扱い(G2)。
  - 時点ごとの表・コマンドの字面・除外対象・git の安全用のオプションは references/unattended-mode.md §7
- **停止**: 保留なら保留の手順(ガード → 未承認の状態の記録と根拠 → 期待バイト適用 → ステージの照合 → commit。同 §5)を行う。失敗扱いなら、止まった時点から改名・保留の行・commit・push をせずに止まる(止まる前にできたものは残る。同 §6)
- **結末**: 完了報告の最後に結果の行を書く(同 §2)
- **発見のイテレーション**(`--discover`): 照合は references/discover-mode.md §7 の表で行う(R を持たない)。止まるのは失敗扱いだけ(保留は無い)。結末は同 §9

## 停止条件のまとめ

| 停止する | 停止しない(自動続行) |
|---|---|
| 要件不明が実装の分岐を左右する / needs-user 残存 / 設計レビュー未完了・本文の不一致 / Issue 方式の本文算出不能・取得失敗 | 命名・内部構造など実装時判断で足りるもの / ファイル方式で設計レビューの行に `本文` が無い(報告して続行) |
| Issue 方式のリポジトリ不一致・算出不能 / 完了後の本文と保持値の不一致 / update-doc の完了検査の失敗 / `task_store: github-issue` のステータス行の欠落・重複 / 他人の Issue の再確認(Phase 0・基準行更新後の最初の依頼前・更新後の差し戻しで最大 `2 + N` 回。最後のチェック更新後・`finalize` 適用後など追加の再取得も、未承認の本文ごとに1回増える。Issue 方式の契約 §5〜6) | 同じ会話で承認した本文が変わっていない再取得(承認値を渡して続行) |
| Issue 方式の push より前の公開失敗。まず会話で報告し、人がやめると決めたとき・セッション終了時だけ Issue に記録する | push・PR の成否を確かめ、push より前の失敗だけ、同じセッションで Issue に記録する前なら、同じ状態の記録と保持値で Phase 5 の再確認を通して再試行できる(契約 §6) |
| Issue 方式の push 以後の失敗(SHA の照合・追跡設定・PR 作成・作成後の照合)。Phase 5 をやり直さず、公開停止を Issue に記録してから、push・PR の成否を確かめ、残った操作だけを手で実行する形で示す(契約 §6) | — |
| 完了条件が検証不能 / 依存タスク未完 | 設計書のレビュー指摘が valid 反映済みで収束した |
| 品質ゲート赤・スコープ縮小・レビュー未収束・完了処理の停止(改名先が既に在る等)・実動確認が「結果待ち」 | doc 同期の needs-user(PR の残課題に転記) |
| タスク分割が必要と判定された | 実動確認が「実施済」か「実施不能」(実施不能は PR の残課題に転記) |
| 無関係な未コミット変更がある(続行可否を確認) | — |
| Phase 4.5 で衝突を解けない・印の無い衝突 / 取り込みの後のレビューが未収束 / 取り込みの後の品質ゲートが赤 | 取り込む commit が無い |
| 節の確かめ(履歴を読む確かめ・P を前提にする確かめ)が落ちた | 節の確かめがすべて通った |
| Phase 4.5 の補助スクリプトの失敗(事前検査で承認が要るもの〈filter・include・textconv・インデックスの印など〉・取り込み先がそれを足した・fetch・名前のぶつかり・作業が取り込み先に含まれる・merge を始められない) | 衝突した・作業の差分が変わる(解いてレビューし直す) |
| 機密の除外に当たるファイルを両方が変えた(名前の変更で機密のパスに作業の変更が入るときを含む) | 無人・発見のイテレーション / 節が無いときの、PR を作らない・parent-child・`repo` が null(取り込みをしない) |
| 権威参照ファイルの「PR の前の手順」に、人が行う手順(このスキルが行えない手順)が残る(PR を開かず、その手順と公開に要る値を報告する) | 節が無い・節の手順をすべて行えた |
| 先行する commit の一覧(S8)で「続行しない」と答えた | 一覧が空・比べられない(報告して続行) |

止まって実行を終えるときは、委託先を閉じる(解決表の軸 11)。
- 閉じる対象: 呼んだ skill(create-task・do-task・update-doc)と Phase 4.5 が残した委託先。
- 例: do-task が結果待ち・中断で止まり、ship-task が止まる場合。
- 閉じない時: 人の答えを待つ間と、無人。

Issue 方式の停止報告は、実装 commit の検証前後を区別する。検証前は `/do-task --issue=<番号>` を案内する。検証後は契約 §6 に従い、やり直す前に push・PR の成否を確かめる。
- 同じ状態の記録と保持値のまま Phase 5 をやり直せるのは、push より前の失敗だけ。同じセッションで Issue に記録する前に限る。この場合だけ公開停止の記録を遅らせる。記録を書いた後は検査つきの Phase 5 をやり直せない。
- push 以後の失敗(SHA の照合・追跡設定・PR 作成・作成後の照合)では、Phase 5 をやり直さない。`実装 commit <sha> は検証済み。公開で停止: <理由>` と Issue に記録してから、push・PR の成否を確かめ、残った操作だけを手で実行する形で示す。
- 記録後の文書同期は `/update-doc --task=#<番号>` を案内する。その後の commit・公開は手動のコマンド列を示す。公開だけ残った場合も、保持した `pr-evidence` と `Closes #<番号>` を使い、本文と対象リポジトリを確かめ直す手順を添える。

無人では、「停止する」の各行を保留か失敗扱いにする(原因で分ける。references/unattended-mode.md §3・§4)。

## 最終ゲート(完了報告前セルフチェック)

完了報告の枠は、Phase 5 の手順 3 で本文に書いた場所を指す。作成後は本文を書き換えない。発見のイテレーションと PR を作らなかったときは、手順 4 に従って既存のタスクの記録か会話に内訳を残す。
Issue 方式で push より前の公開失敗のときは、公開停止を記録するまで内訳を会話に残す(Issue には書かない)。記録の時点は Issue 方式の契約 §6 に従う。

- [ ] 各工程を実行したスキル名とその結果(反復回数・レビュー判定)を記録した
- [ ] 呼んだ skill と Phase 4.5 が起動した委託先のうち、役目を終えたものが残っていない。止まって終えるときも同じ(無人を除く。解決表の軸 11)
- [ ] Phase 2 の続行判定の結果(続行 / 停止 + 根拠)を明記した
- [ ] 品質ゲートが緑で、実動確認が「実施済」か「実施不能」であることを確認してから PR を開いた(または開かなかった理由を書いた)
- [ ] 実装 commit と doc commit を分けた
- [ ] PR 本文の記述がすべてタスク本文・実行結果に裏付けられている(推測を書いていない)
- [ ] Issue 方式では各取得の対象・R・完了後の生本文を確かめ、タスク MD を作っていない。PR を開く場合は同じリポジトリを対象にし、`Closes #<番号>` を書いた
- [ ] PR 本文が [../do-task/references/writing-for-people.md](../do-task/references/writing-for-people.md) の決まりに沿う(転記した決まった行は字面どおり)
- [ ] push・PR をしなかったこと(gh 不在・PR を作らない指定など。無人では結末 `縮退`)があれば理由付きで明記した。実動確認が「実施不能」なら、理由と確認手順を PR の残課題(PR を開かなかったときは完了報告)に転記した
- [ ] 作業ブランチを作ったら、Phase 0 の 4 の 4 項目を報告に残した(一覧が空でなければ PR 本文にも載せた)
- [ ] 無人では、各 commit の手順の最初・直前・直後と push の直前の照合(git 設定のダイジェスト・origin の判定を含む)を通し、タスクのイテレーションの PR を `-R '<repo>'` で作り(作成先を確かめられなければ `縮退`)、結果の行を報告の最後に書いた
- [ ] 発見のイテレーション(`--discover`)では、discover-mode.md §7 の表の時点ごとの照合を通し、`候補_` だけを commit し、結果の行を報告の最後に書いた(PR を開くのは、照合にすべて通ったときだけ)
- [ ] このタスクで worktree を作ったときは、完了報告に PR マージ後の片付けの案内(`git worktree remove <パス>`、`--force` なし)を出した
- [ ] 対話で PR を開いたときは、Phase 4.5 の結果を PR 本文に書いた。無人のタスクのイテレーションは、取り込みも PR の前の手順も行っていないことを書いた。行えない手順が残ったときは、PR を開かずに止めた
- [ ] 取り込み先(PR の base)への merge はしない(Phase 4.5 で取り込み先を作業ブランチへ merge したのは除く)。マージしていない。レビュアーを自動アサインしていない
- [ ] コピー用の枠を最後に 1 つだけ出した。書式が決まった結果の行は枠の外の最後の行に置いた
- [ ] 区切り線と見出しの行を 1 回だけ置いた(`writing-for-people.md` の 8 節「完了報告の型」の形。報告の先頭)

## 関連スキル

- 内部で実行: /create-task(設計)→ /do-task(実装・検証)→ /update-doc --task(doc 同期)
- 片付け: PR のマージ後の worktree などの棚卸しと削除は /cleanup
- 前提: /understand-project(未把握なら Phase 0 で実施)
- 工程を分けて回したい / 途中から再開したい: 各スキルを直接呼ぶ(`/do-task {実際のタスクMDパス}` で Phase 3 から再開できる)
- 既存の Issue から始める場合: `--task=#<番号>` または Issue の URL を指定する(対話のみ)。
- タスク MD が既にある場合: `--task=<タスク MD>` で Phase 2 から始める(設計レビュー済みの MD を、実装から PR まで回す)。実装だけなら /do-task から始める
- 無人ループ: 外側の while は同梱の `scripts/loop.sh` が回し、イテレーションごとに新しいセッションで `--task=<タスク MD> --unattended` を呼ぶ(人のシェル・cron から起動する。契約は [references/loop.md](references/loop.md))
- 発見ループ: `scripts/loop.sh --discover` が、イテレーションごとに `--discover=<発見元> --unattended` を呼ぶ(契約は references/discover-mode.md と loop.md の発見モード)。
  - 発見元は /data-audit と /create-task --refactor の候補モード(`--candidates`)。
  - merge された `候補_` の採用は `/create-task <候補_ のパス>` で行い、その後の実装は `--task=<進行中_ のパス>` で回す

## Git の共通の安全用のオプション

対話・無人を問わず、読み取り・インデックスと作業ツリーの変更・commit・ネットワークを使う Git 呼出は `base-commit.md` の Git の安全用のオプションを付ける。
- 手順 3 の事前検査の直後に(発見のイテレーションでは、前提の確かめの中で)、同じ文書の「設定の hook の打ち消しと、git の形」のとおり hook の名前を読む。以後のすべての git に、名前ごとの `-c hook.<名前>.enabled=false` を足す。読めなければ止める(無人では失敗扱い)。
- ステージ・commit・ブランチの移動は、同じ節の表の形だけを使う。
- 品質確認は hook に依存させない。
- フィルターの例外は `base-commit.md` の `precheck` が許したものだけを明示無効化する。
- 公開はこの規則に加えて `publish-guard.py` を通す。
