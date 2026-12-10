# bakufu bot を「Discord幕府」で常時稼働させる

GitHubに置いたプログラムを、電源とネットワークが常時使えるLinux VPSで起動します。DiscordにはそのVPSから接続します。初回に必要なものは、Discord幕府を管理できるアカウント、Botトークン、Discord幕府のサーバーID、Docker EngineとCompose v2が使えるVPSです。

## 1. Discordに専用Botを作る

1. [Discord Developer Portal](https://discord.com/developers/applications)で「New Application」を選び、名前を **bakufu bot** にします。「Bot」で表示名を確認します。
2. 「Bot」→「Token」→「Reset Token」でトークンを発行し、パスワード管理アプリなどに保存します。この値は後でVPSの `.env` に入力します。Privileged Gateway Intents の3項目はすべてオフで動作します。
3. 「Installation」の Installation Contexts で **Guild Install** を選択し、User Install をオフにします。Install Link は **Discord Provided Link** に設定します。
4. Default Install Settings の Guild Install に `applications.commands` と `bot` を追加します。Bot Permissions で **View Channels**（チャンネルを見る）、**Send Messages**（メッセージを送信）、**Embed Links**（埋め込みリンク）、**Manage Roles**（ロールの管理）、**Manage Channels**（チャンネルの管理）を選び、変更を保存します。招待URLで権限を指定する場合は `permissions=268454928` です。Administrator はオフで運用できます。
5. Install Link のURLをコピーし、サーバー所有者のアカウントで開きます。「サーバーに追加」で **Discord幕府** を選び、権限を確認して追加します。
6. Discordの「ユーザー設定」→「詳細設定」で「開発者モード」を有効にします。左のサーバー一覧で **Discord幕府** を右クリックし、「サーバーIDをコピー」を選びます。これが `DISCORD_GUILD_ID` の数字です。
7. 使用するチャンネルで、参加者に「アプリコマンドを使う」を許可します。Botが作成するゲーム用ロールは、サーバー設定の「ロール」で **bakufu bot** の管理ロールより下に配置します。Botは自分の最上位ロールより下にあるロールを付与できます。Botが作るゲーム用ロールは権限をすべてオフにし、メンバー一覧でのグループ表示と全員からのメンションを有効にします。台帳に記録済みのゲーム用ロールにも、この2項目を同期します。

[Discord公式のアプリ作成・招待手順](https://docs.discord.com/developers/quick-start/getting-started) · [サーバーIDの取得](https://support.discord.com/hc/en-us/articles/206346498-Where-can-I-find-my-User-Server-Message-ID) · [ロールの位置と権限](https://docs.discord.com/developers/topics/permissions#permission-hierarchy)

## 2. VPSで起動する

以下はUbuntuなど、systemdを使うLinux VPSでの例です。Windowsから操作する場合はPowerShellで `ssh ユーザー名@VPSのアドレス` を実行し、接続先のLinuxで以下を入力します。事前にGit、Docker Engine、Docker Composeプラグインを導入します。Docker操作に管理者権限が必要な環境では、以下の `docker` コマンドの先頭に `sudo` を付けます。[Ubuntu用の導入手順](https://docs.docker.com/engine/install/ubuntu/)

```bash
git clone https://github.com/uni-tadayasu/discord-castle.git
cd discord-castle
umask 077
cp .env.example .env
chmod 600 .env
nano .env
```

`.env` の `DISCORD_TOKEN=` の右側にBotトークンを、`DISCORD_GUILD_ID=` の右側にDiscord幕府のサーバーIDを貼り付けます。nanoでは Ctrl+O → Enter で保存し、Ctrl+X で閉じます。トークンの入力先はVPSのこのファイルです。Discordで共有したりGitHubに登録すると、その値を知った人がBotを操作できます。

```bash
sudo systemctl enable --now docker.service containerd.service
docker compose config --quiet
docker compose up -d --build
docker compose ps
docker compose logs --tail 50 bakufu
```

Discord幕府で `/b` を実行し、自分だけに見える大手門で「藩」→「藩一覧」→「省略して進む」を選びます。全国の藩帳が開けば接続完了です。「藩」の画面に戻って「所属」で仕官し、プロフィールのロールと「藩籍」の表示を確認できます。サーバー所有者が将軍になり、所有権を移すと、将軍の任免権も新しい所有者に移ります。

Botは起動後と、その後の定期同期で城内のチャンネルを整備します。同名のカテゴリと、その配下にある同名のテキストチャンネルは再利用します。登録したDiscordのIDをSQLiteに保存するので、管理者が後から改名しても同じ部屋を使います。新規のテキストチャンネルはカテゴリの権限を引き継ぎます。[チャンネルとコマンドの一覧](../README.md#大手門からできること)

SSHを終了してもコンテナは稼働します。VPSの電源が入った状態が前提です。Dockerが起動時に立ち上がり、稼働中だったBotは `restart: unless-stopped` で再起動します。運営者が `docker compose stop` で停止した場合の再開は `docker compose up -d` です。BotはDiscord Gatewayへ外向きに接続するため、Web公開用のポート開放やドメイン取得は不要です。[再起動ポリシー](https://docs.docker.com/engine/containers/start-containers-automatically/) · [Dockerの自動起動](https://docs.docker.com/engine/install/linux-postinstall/)

## 3. バックアップ・更新・復元

藩籍、内政、任官記録などは名前付きボリューム内の `/data/bakufu.sqlite3` に保存されます。サービスは1台・1プロセスで起動します。通常のイメージ更新・コンテナ再作成でボリュームを引き継ぎます。ボリュームを削除する `docker compose down -v` は、全データの破棄を意図した場合だけ使用してください。[Dockerのボリューム](https://docs.docker.com/engine/storage/volumes/)

**稼働中のバックアップ。** リポジトリのディレクトリから実行します。SQLiteのバックアップAPIで一貫したスナップショットを作り、サーバーIDと整合性を確認してから書き出します。成功したファイルはVPSとは別の保管先にもコピーしてください。[SQLiteバックアップAPI](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup)

```bash
umask 077
mkdir -p "$HOME/bakufu-backups"
snapshot=$(mktemp "$HOME/bakufu-backups/$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX.part")
if docker compose exec -T bakufu python -m bakufu.backup export > "$snapshot"; then
    mv "$snapshot" "${snapshot%.part}.sqlite3"
    echo "保存しました: ${snapshot%.part}.sqlite3"
else
    rm -f "$snapshot"
    echo "保存に失敗しました。ログを確認してください。" >&2
fi
```

**プログラムの更新。** 先にバックアップを保存し、同じリポジトリのディレクトリで次を実行します。

```bash
git pull --ff-only
docker compose up -d --build
docker compose logs --tail 50 bakufu
```

**スナップショットからの復元。** 保存時点以降のゲームデータが置き換わるため、まず現在の状態を別のバックアップに保存します。次の `backup` に復元したいファイルの実際のパスを入れます。空のボリュームから復元する場合は、先に同じDiscordサーバーの `.env` とBotのイメージを用意してください。

```bash
backup="$HOME/bakufu-backups/復元したいファイル名.sqlite3"
docker compose stop bakufu
docker compose run --rm --no-deps -T bakufu python -m bakufu.backup restore < "$backup" &&
    docker compose up -d
```

復元後は `/h` →「藩籍」と `/e` →「城下」で表示を確認します。Discord側のロールと保存時点の任官に差がある場合は、将軍が `/r` →「役職同期」で該当する藩士の表示を揃えます。スナップショット作成後にDiscord上で新設されたロールは、そのファイルにロールIDの記録がありません。重複した場合はサーバーの「ロール」で両方のIDと付与先を確認し、使い終えた方を整理してください。

## 起動や任免で迷ったとき

| 状況 | 確認する場所 |
| --- | --- |
| Botがオフライン | VPSで `docker compose ps` と `docker compose logs --tail 100 bakufu` を確認します。トークンを再発行した後は `.env` も更新し、`docker compose up -d --force-recreate` を実行します。 |
| コマンドが候補に出ない | `.env` に「Discord幕府」のサーバーIDが入っているか、Guild Install で招待したか、対象チャンネルで参加者がアプリコマンドを使えるかを確認します。 |
| 所属や任官は保存されたがロールが付かない | 「サーバー設定」→「ロール」でBotの「ロールの管理」と、Botの管理ロールがゲーム用ロールより上にあることを確認し、将軍が `/r` →「役職同期」で該当する藩士を選びます。 |
| 城内の部屋や仕官先の屋敷ができない | 「サーバー設定」→「ロール」でBotに「チャンネルの管理」を付けます。既存カテゴリでBotの権限を個別設定している場合は、そのカテゴリの権限も確認してください。次の定期同期で不足分を作ります。 |
| ログに同名のカテゴリや部屋が複数あると出る | 城内で使う方に元の名前を残し、もう一方を改名します。次の定期同期で使用先が登録されます。 |
| VPS再起動後も停止したまま | `systemctl is-enabled docker` と `docker compose ps -a` で状態を確認し、リポジトリのディレクトリで `docker compose up -d` を実行します。 |
