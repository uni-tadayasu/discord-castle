# 月額0円で「Discord幕府」を常時稼働させる

PCSの **Discord bot 無料プラン** を使います。BotはPCS上で動くので、普段使っているPCは電源を切れます。Discordでは英字1文字の6コマンドから、日本語の操作画面を開きます。`/b` から全28機能を利用でき、藩籍・所持金・役職はSQLiteに保存します。

## 無料枠を申し込む

1. PCSの無料プランのページで、月額が **¥0** の「無料プランを申し込む」を開きます。[PCS 無料プラン](https://pcs-cloud.jp/free)
2. PCSアカウントを作成してSMS認証を済ませ、作成から30日以上たったDiscordアカウントを連携します。PCS公式Discordに参加し、利用中は参加を継続します。
3. 申し込みの「言語」は **Python** を選びます。無料枠は1台、メモリ256 MB、ディスク2 GBです。公式案内では支払い情報の登録・更新手続きが不要で、新規受付は毎月先着50台です。申し込みはVPN・プロキシを切った通常の接続から行います。[利用条件](https://pcs-cloud.jp/free) · [対応するPythonと起動方法](https://pcs-cloud.jp/news/bot-languages-2026)

## Botを起動する

1. Discordの開発者ポータルで既存の **bakufu bot** を選びます。チャットなどに貼ったトークンは「Bot」→「Reset Token」で再発行します。招待先は「Discord幕府」です。Discordの「開発者モード」を有効にし、サーバーアイコンを右クリックして「サーバーIDをコピー」します。[Discord Developer Portal](https://discord.com/developers/applications) · [招待時の権限設定](operations.md#1-discordに専用botを作る)
2. 配布ZIPをダウンロードし、PCS管理画面からアップロードして展開します。サーバーのルートに `main.py`・`requirements.txt`・`bakufu/` が並ぶ状態にします。[bakufu-bot.zip](https://github.com/uni-tadayasu/discord-castle/releases/latest/download/bakufu-bot.zip)
3. PCSのファイル管理で、`main.py` と同じ場所に **`.env`** という名前のファイルを作ります。下記の2行の右辺を実際の値にして保存します。入力先はご自身のPCSサーバーです。サーバーIDは「Discord幕府」の数字を使います。

```dotenv
DISCORD_TOKEN=再発行したBotトークン
DISCORD_GUILD_ID=Discord幕府のサーバーID
```

4. 「起動の設定」で **`main.py`** を選び、起動します。初回はPCSが `requirements.txt` を読み、ライブラリをインストールします。
5. ログに「幕府の専用コマンドを登録しました」が出たら、「Discord幕府」で **`/b`** を実行します。自分だけに見える大手門で「藩」→「藩一覧」→「省略して進む」を選び、全国の藩帳が開けば稼働開始です。「ディスコード城」「幕府政庁」が表示されない場合は、「サーバー設定」→「ロール」でBotに「チャンネルの管理」を付けます。次の定期同期で城内の部屋と藩士のいる藩の屋敷が整います。役職が反映待ちの場合は、サーバー設定でBotに「ロールの管理」を付け、Botのロールをゲーム用ロールより上に置いてください。

## 更新とセーブデータ

藩籍や財布は `data/bakufu.sqlite3` に保存されます。初回は `/b` →「藩」→「所属」で仕官します。大手門に戻り「内政」→「俸禄」で受け取った後、PCSでBotを再起動し、`/e` →「財布」で所持金を確認できます。

更新前にBotを停止し、`data/` 内の全ファイルを手元に保存してください。`bakufu.sqlite3-wal` や `bakufu.sqlite3-shm` があれば一緒に保存します。新しい配布ZIPを同じフォルダーへ展開して再起動すると、既存の `.env` と `data/` を読み込みます。PCSを解約したり公式Discordから退出したりする前にもバックアップを取ってください。公式案内では、退出の確認から24時間後にサーバーが停止し、停止から7日後にファイルも削除されます。[無料プランの利用条件](https://pcs-cloud.jp/free)
