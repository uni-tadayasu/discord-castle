from dataclasses import dataclass
import time
import unicodedata

from .db import Database, GameError
from .roles import queue_member_sync


TRANSFER_INTERVAL = 7 * 24 * 60 * 60
ROSTER_PAGE_SIZE = 15


@dataclass(frozen=True)
class Han:
    name: str
    kana: str
    region: str
    aliases: tuple[str, ...]


# Different periods are represented together for gameplay. Historical references:
# https://geoshape.ex.nii.ac.jp/av/han/
# https://view.ash.jp/inf/han
# https://www.archives.go.jp/ayumi/kobetsu/m12_1879_01.html (Ryukyu, Meiji era)
# Every row has a canonical name, reading, and optional alternative names.
_REGIONAL_NAMES = {
    "北海道": """
松前藩 まつまえ
""",
    "東北": """
弘前藩 ひろさき 津軽藩
八戸藩 はちのへ
盛岡藩 もりおか 南部藩
仙台藩 せんだい 伊達藩
一関藩 いちのせき
久保田藩 くぼた 秋田藩
庄内藩 しょうない 鶴岡藩
新庄藩 しんじょう
山形藩 やまがた
米沢藩 よねざわ
会津藩 あいづ
二本松藩 にほんまつ
白河藩 しらかわ
相馬中村藩 そうまなかむら
""",
    "関東": """
水戸藩 みと
土浦藩 つちうら
古河藩 こが
宇都宮藩 うつのみや
喜連川藩 きつれがわ
前橋藩 まえばし
高崎藩 たかさき
館林藩 たてばやし
川越藩 かわごえ
忍藩 おし
岩槻藩 いわつき
佐倉藩 さくら
大多喜藩 おおたき
館山藩 たてやま
小田原藩 おだわら
""",
    "北陸・甲信越": """
新発田藩 しばた
長岡藩 ながおか
高田藩 たかだ
富山藩 とやま
加賀藩 かが 金沢藩
大聖寺藩 だいしょうじ
福井藩 ふくい
小浜藩 おばま
松代藩 まつしろ
松本藩 まつもと
上田藩 うえだ
諏訪藩 すわ 高島藩
甲府藩 こうふ
""",
    "東海": """
尾張藩 おわり 名古屋藩
岡崎藩 おかざき
刈谷藩 かりや
加納藩 かのう
大垣藩 おおがき
郡上藩 ぐじょう 郡上八幡藩
掛川藩 かけがわ
浜松藩 はままつ
沼津藩 ぬまづ
""",
    "近畿": """
津藩 つ 安濃津藩
桑名藩 くわな
伊勢亀山藩 いせかめやま
彦根藩 ひこね
膳所藩 ぜぜ
淀藩 よど
宮津藩 みやづ
福知山藩 ふくちやま
岸和田藩 きしわだ
高槻藩 たかつき
姫路藩 ひめじ
明石藩 あかし
赤穂藩 あこう
大和郡山藩 やまとこおりやま 郡山藩
紀州藩 きしゅう 和歌山藩 紀伊藩
""",
    "中国": """
鳥取藩 とっとり
松江藩 まつえ
浜田藩 はまだ
津和野藩 つわの
岡山藩 おかやま
津山藩 つやま
備中松山藩 びっちゅうまつやま
広島藩 ひろしま
福山藩 ふくやま
長州藩 ちょうしゅう 萩藩 山口藩
長府藩 ちょうふ
""",
    "四国": """
徳島藩 とくしま
高松藩 たかまつ
丸亀藩 まるがめ
伊予松山藩 いよまつやま
大洲藩 おおず
宇和島藩 うわじま
土佐藩 とさ 高知藩
""",
    "九州": """
福岡藩 ふくおか
久留米藩 くるめ
柳川藩 やながわ
小倉藩 こくら
佐賀藩 さが
唐津藩 からつ
平戸藩 ひらど
大村藩 おおむら
島原藩 しまばら
対馬府中藩 つしまふちゅう 対馬藩 厳原藩
熊本藩 くまもと
人吉藩 ひとよし
中津藩 なかつ
臼杵藩 うすき
岡藩 おか
延岡藩 のべおか
飫肥藩 おび
薩摩藩 さつま 鹿児島藩
""",
    "沖縄": """
琉球藩 りゅうきゅう
""",
}


def _catalog():
    result = {}
    for region, rows in _REGIONAL_NAMES.items():
        for line in rows.strip().splitlines():
            name, kana, *aliases = line.split()
            result[name] = Han(name, kana, region, tuple(aliases))
    return result


CATALOG = _catalog()
REGIONS = tuple(_REGIONAL_NAMES)


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value.strip())
    # Katakana -> hiragana, so kana conventions and input methods are interchangeable.
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in value)


def _names(han: Han) -> tuple[str, ...]:
    return (han.name, han.kana + "はん", *han.aliases)


def matching_han(query: str) -> list[Han]:
    needle = _normalize(query)
    return [
        han for han in CATALOG.values()
        if needle in han.region or any(needle in name for name in _names(han))
    ]


def get_han(query: str) -> Han:
    value = _normalize(query)
    for han in CATALOG.values():
        if any(value in (name, name.removesuffix("藩").removesuffix("はん"))
               for name in _names(han)):
            return han
    raise GameError("その藩は見つかりません。藩名の候補を選ぶか、/藩 一覧 で確認してください。")


def enrollment(db: Database, user_id: int):
    with db.read() as conn:
        row = conn.execute(
            "SELECT han, joined_at FROM players WHERE user_id = ?", (user_id,)
        ).fetchone()
    return row


def enroll(db: Database, user_id: int, han_name: str, *, now: int | None = None) -> Han:
    han = get_han(han_name)
    joined_at = int(time.time()) if now is None else now
    with db.transaction() as conn:
        row = conn.execute("SELECT han FROM players WHERE user_id = ?", (user_id,)).fetchone()
        if row:
            raise GameError(f"すでに{row['han']}に所属しています。所属先を変えるには /藩 転藩 を使ってください。")
        conn.execute(
            "INSERT INTO players (user_id, han, joined_at) VALUES (?, ?, ?)",
            (user_id, han.name, joined_at),
        )
        queue_member_sync(conn, user_id)
    return han


def transfer(db: Database, user_id: int, han_name: str, *, now: int | None = None) -> tuple[str, Han]:
    han = get_han(han_name)
    moved_at = int(time.time()) if now is None else now
    with db.transaction() as conn:
        player = conn.execute(
            "SELECT han, joined_at FROM players WHERE user_id = ?", (user_id,)
        ).fetchone()
        if not player:
            raise GameError("まず /藩 所属 で最初の藩を選んでください。")
        if player["han"] == han.name:
            raise GameError(f"すでに{han.name}に所属しています。")
        allowed_at = player["joined_at"] + TRANSFER_INTERVAL
        if moved_at < allowed_at:
            raise GameError(f"転藩は現在の藩に入って7日後から可能です。次回は <t:{allowed_at}:F> です。")
        conn.execute(
            "UPDATE players SET han = ?, joined_at = ? WHERE user_id = ?",
            (han.name, moved_at, user_id),
        )
        queue_member_sync(conn, user_id)
    return player["han"], han


def roster(db: Database, han_name: str, page: int = 1):
    han = get_han(han_name)
    with db.read() as conn:
        total = conn.execute("SELECT COUNT(*) FROM players WHERE han = ?", (han.name,)).fetchone()[0]
        pages = max(1, (total + ROSTER_PAGE_SIZE - 1) // ROSTER_PAGE_SIZE)
        if not 1 <= page <= pages:
            raise GameError(f"名簿は全{pages}ページです。1〜{pages}を指定してください。")
        rows = conn.execute(
            "SELECT user_id, joined_at FROM players WHERE han = ? ORDER BY joined_at, user_id LIMIT ? OFFSET ?",
            (han.name, ROSTER_PAGE_SIZE, (page - 1) * ROSTER_PAGE_SIZE),
        ).fetchall()
    return han, total, pages, rows
