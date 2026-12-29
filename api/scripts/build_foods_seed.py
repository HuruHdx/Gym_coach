"""Build api/assets/foods_seed.json from Chinese Food Composition Table SQL + custom core.

Phase-1 offline only — no DB / API / frontend mutations.

Usage (from api/):
  .\\.venv\\Scripts\\python.exe scripts/build_foods_seed.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

API_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = API_DIR.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from custom_core_foods import CUSTOM_CORE_FOODS  # noqa: E402

DEFAULT_SQL = Path(
    r"C:\Users\Administrator\Desktop\资料\openGym动作库数据\openGym动作库数据\chinese_foods.sql"
)
FALLBACK_SQL = API_DIR / "assets" / "opengym" / "chinese_foods.sql"
OUT_JSON = API_DIR / "assets" / "foods_seed.json"
ICON_DIR = REPO_ROOT / "web" / "public" / "foods" / "3d"

CATEGORIES = (
    "主食谷薯",
    "肉蛋水产",
    "豆奶乳品",
    "蔬菜菌菇",
    "水果",
    "坚果油脂",
    "饮品补剂",
    "常见熟食外食",
)
COOK_STATES = ("raw", "cooked", "ready")

# ---------------------------------------------------------------------------
# Explicit core renames / aliases for high-frequency GB staples (food_code →)
# ---------------------------------------------------------------------------
CORE_OVERRIDES: dict[str, dict[str, Any]] = {
    # Poultry / meat / egg
    "091112": {
        "name_zh": "鸡胸肉（生）",
        "aliases": ["鸡胸脯肉", "鸡胸", "鸡胸肉"],
        "cook_state": "raw",
    },
    "091113": {"name_zh": "鸡腿（生）", "aliases": ["鸡腿", "鸡全腿"], "cook_state": "raw"},
    "091114": {"name_zh": "鸡翅（生）", "aliases": ["鸡翅", "鸡翅膀"], "cook_state": "raw"},
    "091101x": {"name_zh": "鸡肉（生）", "aliases": ["鸡", "整鸡"], "cook_state": "raw"},
    "111101x": {"name_zh": "鸡蛋", "aliases": ["鸡蛋", "全蛋", "鲜鸡蛋"], "cook_state": "raw"},
    # 111102 国标原名是「鸡蛋（白皮）」全蛋 138kcal，绝不是蛋清
    "111102": {"name_zh": "鸡蛋（白皮）", "aliases": ["白皮鸡蛋"], "cook_state": "raw", "core": False},
    # 真正的蛋清
    "111105": {
        "name_zh": "鸡蛋白（生）",
        "aliases": ["蛋清", "蛋白", "鸡蛋白", "生蛋清"],
        "cook_state": "raw",
    },
    "111107": {"name_zh": "鸡蛋黄（生）", "aliases": ["蛋黄", "鸡蛋黄"], "cook_state": "raw"},
    "114101": {"name_zh": "鹌鹑蛋", "aliases": ["鹌鹑蛋"], "cook_state": "raw"},
    "112101": {"name_zh": "鸭蛋", "aliases": ["鸭蛋"], "cook_state": "raw"},
    "112201": {"name_zh": "皮蛋", "aliases": ["松花蛋", "皮蛋", "松花蛋（鸭蛋）"], "cook_state": "ready"},
    "082108x": {
        "name_zh": "瘦牛肉（生）",
        "aliases": ["牛肉", "瘦牛肉", "牛肉（瘦）"],
        "cook_state": "raw",
    },
    "082101x": {"name_zh": "牛肉（生）", "aliases": ["牛肉"], "cook_state": "raw"},
    "082105": {
        "name_zh": "牛里脊（生）",
        "aliases": ["牛柳", "牛里脊", "里脊牛肉"],
        "cook_state": "raw",
    },
    "082119": {
        "name_zh": "牛腱（生）",
        "aliases": ["牛腱子", "牛展", "牛腱"],
        "cook_state": "raw",
    },
    "082116": {"name_zh": "牛腩（生）", "aliases": ["牛腩", "牛腹部肉"], "cook_state": "raw"},
    "081101x": {"name_zh": "猪肉（生）", "aliases": ["猪肉"], "cook_state": "raw"},
    "081102": {"name_zh": "猪瘦肉（生）", "aliases": ["瘦猪肉", "猪瘦肉"], "cook_state": "raw"},
    "083101x": {"name_zh": "羊肉（生）", "aliases": ["羊肉"], "cook_state": "raw"},
    # Seafood
    "122106": {"name_zh": "对虾（生）", "aliases": ["对虾", "大虾", "虾"], "cook_state": "raw"},
    "122109": {"name_zh": "基围虾（生）", "aliases": ["基围虾", "虾"], "cook_state": "raw"},
    "122121": {"name_zh": "南美白对虾（生）", "aliases": ["白对虾", "南美白对虾", "虾"], "cook_state": "raw"},
    "122204": {"name_zh": "虾仁（生）", "aliases": ["虾仁", "红虾仁"], "cook_state": "raw"},
    "121228": {
        "name_zh": "三文鱼（生）",
        "aliases": ["三文鱼", "鲑鱼", "大马哈鱼"],
        "cook_state": "raw",
    },
    "121226": {"name_zh": "鲈鱼（生）", "aliases": ["鲈鱼", "鲈花"], "cook_state": "raw"},
    "121203": {"name_zh": "带鱼（生）", "aliases": ["带鱼", "刀鱼"], "cook_state": "raw"},
    "121102": {"name_zh": "草鱼（生）", "aliases": ["草鱼"], "cook_state": "raw"},
    "121133": {"name_zh": "鲫鱼（生）", "aliases": ["鲫鱼"], "cook_state": "raw"},
    "121239": {"name_zh": "鳕鱼（生）", "aliases": ["鳕鱼"], "cook_state": "raw"},
    "121262": {"name_zh": "金枪鱼肉（生）", "aliases": ["金枪鱼", "吞拿鱼"], "cook_state": "raw"},
    "124201x": {"name_zh": "蛤蜊（生）", "aliases": ["蛤蜊", "花蛤"], "cook_state": "raw"},
    "124111": {"name_zh": "扇贝（生）", "aliases": ["扇贝"], "cook_state": "raw"},
    "129001": {"name_zh": "海参（鲜）", "aliases": ["海参"], "cook_state": "raw"},
    "123004": {"name_zh": "梭子蟹（生）", "aliases": ["梭子蟹", "蟹"], "cook_state": "raw"},
    # Dairy / soy
    "101101x": {
        "name_zh": "纯牛奶（全脂）",
        "aliases": ["纯牛奶", "全脂牛奶", "牛奶"],
        "cook_state": "ready",
    },
    "101152x": {
        "name_zh": "纯牛奶（低脂）",
        "aliases": ["低脂牛奶", "低脂奶", "纯牛奶", "牛奶"],
        "cook_state": "ready",
    },
    "101161x": {
        "name_zh": "纯牛奶（脱脂）",
        "aliases": ["脱脂牛奶", "脱脂奶", "纯牛奶", "牛奶"],
        "cook_state": "ready",
    },
    "103001x": {
        "name_zh": "酸奶（全脂）",
        "aliases": ["酸奶", "全脂酸奶", "原味酸奶"],
        "cook_state": "ready",
    },
    "103002": {"name_zh": "酸奶", "aliases": ["酸奶", "原味酸奶"], "cook_state": "ready"},
    "104001": {"name_zh": "奶酪", "aliases": ["干酪", "芝士", "奶酪"], "cook_state": "ready"},
    "104014": {"name_zh": "低脂奶酪", "aliases": ["低脂芝士", "低脂奶酪"], "cook_state": "ready"},
    "105004": {"name_zh": "黄油", "aliases": ["黄油", "白脱"], "cook_state": "ready"},
    "102101x": {"name_zh": "全脂奶粉", "aliases": ["奶粉", "全脂奶粉"], "cook_state": "raw"},
    "031301x": {"name_zh": "豆腐", "aliases": ["豆腐", "老豆腐"], "cook_state": "ready"},
    "031306": {"name_zh": "北豆腐", "aliases": ["北豆腐", "老豆腐"], "cook_state": "ready"},
    "031307": {"name_zh": "南豆腐", "aliases": ["南豆腐", "嫩豆腐"], "cook_state": "ready"},
    "031510x": {"name_zh": "豆腐干", "aliases": ["豆干", "豆腐干"], "cook_state": "ready"},
    "031405": {"name_zh": "豆浆", "aliases": ["豆浆", "原味豆浆"], "cook_state": "ready"},
    "031305": {"name_zh": "豆腐脑", "aliases": ["豆腐脑", "豆花"], "cook_state": "ready"},
    "031506": {"name_zh": "油豆腐", "aliases": ["油豆腐"], "cook_state": "ready"},
    # Grains / tubers
    "012401x": {
        "name_zh": "米饭（熟）",
        "aliases": ["米饭", "白米饭", "蒸米饭"],
        "cook_state": "cooked",
    },
    "012001x": {"name_zh": "大米（生）", "aliases": ["大米", "稻米", "米"], "cook_state": "raw"},
    "012216": {"name_zh": "糙米（生）", "aliases": ["糙米"], "cook_state": "raw"},
    "011404x": {
        "name_zh": "馒头",
        "aliases": ["馒头", "白馒头", "刀切馒头"],
        "cook_state": "cooked",
    },
    "011301x": {"name_zh": "挂面（生）", "aliases": ["挂面", "干面条"], "cook_state": "raw"},
    "011305x": {"name_zh": "面条（生）", "aliases": ["面条", "生面条"], "cook_state": "raw"},
    "011201x": {"name_zh": "小麦粉", "aliases": ["面粉", "小麦粉"], "cook_state": "raw"},
    "019012": {"name_zh": "燕麦（生）", "aliases": ["燕麦", "燕麦片"], "cook_state": "raw"},
    "019005": {"name_zh": "荞麦（生）", "aliases": ["荞麦"], "cook_state": "raw"},
    "019010": {"name_zh": "荞麦面（生）", "aliases": ["荞麦面"], "cook_state": "raw"},
    "015101": {"name_zh": "小米（生）", "aliases": ["小米"], "cook_state": "raw"},
    "015103": {
        "name_zh": "小米粥",
        "aliases": ["小米粥", "小米稀饭"],
        "cook_state": "cooked",
    },
    "021205": {
        "name_zh": "红薯（生）",
        "aliases": ["甘薯（红心）", "山芋", "红薯", "甘薯", "地瓜"],
        "cook_state": "raw",
    },
    "021101": {
        "name_zh": "土豆（生）",
        "aliases": ["马铃薯", "土豆", "洋芋"],
        "cook_state": "raw",
    },
    "021107": {"name_zh": "土豆（煮）", "aliases": ["煮土豆", "马铃薯（煮）"], "cook_state": "cooked"},
    "047104": {"name_zh": "山药（生）", "aliases": ["山药", "薯蓣"], "cook_state": "raw"},
    "013101": {"name_zh": "玉米（鲜）", "aliases": ["鲜玉米", "玉米"], "cook_state": "raw"},
    # Fruit
    "065033": {"name_zh": "香蕉（生）", "aliases": ["香蕉", "甘蕉"], "cook_state": "raw"},
    "061101x": {"name_zh": "苹果（生）", "aliases": ["苹果"], "cook_state": "raw"},
    "061201x": {"name_zh": "梨（生）", "aliases": ["梨"], "cook_state": "raw"},
    "062101x": {"name_zh": "桃（生）", "aliases": ["桃子", "桃"], "cook_state": "raw"},
    "063101x": {"name_zh": "葡萄（生）", "aliases": ["葡萄"], "cook_state": "raw"},
    "066201x": {"name_zh": "西瓜（生）", "aliases": ["西瓜"], "cook_state": "raw"},
    "063910": {"name_zh": "草莓（生）", "aliases": ["草莓"], "cook_state": "raw"},
    "063909": {
        "name_zh": "猕猴桃（生）",
        "aliases": ["猕猴桃", "奇异果", "中华猕猴桃"],
        "cook_state": "raw",
    },
    "065011": {"name_zh": "芒果（生）", "aliases": ["芒果"], "cook_state": "raw"},
    "065002": {"name_zh": "菠萝（生）", "aliases": ["菠萝", "凤梨"], "cook_state": "raw"},
    "065023": {"name_zh": "火龙果（生）", "aliases": ["火龙果", "红龙果"], "cook_state": "raw"},
    "064302": {"name_zh": "柠檬（生）", "aliases": ["柠檬"], "cook_state": "raw"},
    "064301": {"name_zh": "柚子（生）", "aliases": ["柚", "文旦", "柚子"], "cook_state": "raw"},
    "064303": {"name_zh": "西柚（生）", "aliases": ["葡萄柚", "西柚"], "cook_state": "raw"},
    "062902": {"name_zh": "樱桃（生）", "aliases": ["樱桃", "车厘子"], "cook_state": "raw"},
    "065017": {"name_zh": "椰子", "aliases": ["椰子"], "cook_state": "raw"},
    "062301": {"name_zh": "鲜枣", "aliases": ["鲜枣", "枣"], "cook_state": "raw"},
    # Veg / mushroom
    "045217": {
        "name_zh": "西兰花（生）",
        "aliases": ["西兰花", "绿菜花"],
        "cook_state": "raw",
    },
    "045216": {"name_zh": "菜花（生）", "aliases": ["花椰菜", "菜花"], "cook_state": "raw"},
    "045301": {"name_zh": "菠菜（生）", "aliases": ["菠菜"], "cook_state": "raw"},
    "045333": {"name_zh": "生菜（生）", "aliases": ["生菜", "叶用莴苣"], "cook_state": "raw"},
    "043119": {
        "name_zh": "番茄（生）",
        "aliases": ["西红柿", "番茄", "番茄（鲜）"],
        "cook_state": "raw",
    },
    "043208": {"name_zh": "黄瓜（生）", "aliases": ["黄瓜", "青瓜"], "cook_state": "raw"},
    "041201": {"name_zh": "胡萝卜（生）", "aliases": ["胡萝卜", "红萝卜"], "cook_state": "raw"},
    "045101x": {"name_zh": "大白菜（生）", "aliases": ["大白菜", "白菜"], "cook_state": "raw"},
    "045201": {"name_zh": "卷心菜（生）", "aliases": ["圆白菜", "包菜", "卷心菜"], "cook_state": "raw"},
    "043101x": {"name_zh": "茄子（生）", "aliases": ["茄子"], "cook_state": "raw"},
    "042120": {"name_zh": "四季豆（生）", "aliases": ["四季豆", "菜豆", "芸豆"], "cook_state": "raw"},
    "045125": {"name_zh": "油菜（生）", "aliases": ["油菜"], "cook_state": "raw"},
    "044301": {"name_zh": "洋葱（生）", "aliases": ["洋葱", "葱头"], "cook_state": "raw"},
    "044101": {"name_zh": "大蒜（生）", "aliases": ["大蒜", "蒜头", "蒜"], "cook_state": "raw"},
    "043213": {"name_zh": "南瓜（生）", "aliases": ["南瓜", "倭瓜"], "cook_state": "raw"},
    "043221": {"name_zh": "冬瓜（生）", "aliases": ["冬瓜"], "cook_state": "raw"},
    "051019": {"name_zh": "香菇（鲜）", "aliases": ["香菇", "鲜香菇"], "cook_state": "raw"},
    "051008": {"name_zh": "金针菇（鲜）", "aliases": ["金针菇"], "cook_state": "raw"},
    "051014": {"name_zh": "木耳（水发）", "aliases": ["黑木耳", "木耳"], "cook_state": "ready"},
    "051051": {"name_zh": "杏鲍菇（鲜）", "aliases": ["杏鲍菇"], "cook_state": "raw"},
    "051015": {"name_zh": "平菇（鲜）", "aliases": ["平菇"], "cook_state": "raw"},
    "052002": {"name_zh": "海带（鲜）", "aliases": ["海带"], "cook_state": "raw"},
    "052008": {"name_zh": "紫菜（干）", "aliases": ["紫菜"], "cook_state": "raw"},
    # Nuts / oils
    "071004": {"name_zh": "核桃（干）", "aliases": ["核桃", "胡桃"], "cook_state": "ready"},
    "071014": {"name_zh": "杏仁", "aliases": ["杏仁", "大杏仁"], "cook_state": "ready"},
    "071036": {"name_zh": "腰果（熟）", "aliases": ["腰果"], "cook_state": "ready"},
    "071039": {"name_zh": "开心果（熟）", "aliases": ["开心果"], "cook_state": "ready"},
    "072001": {"name_zh": "花生（生）", "aliases": ["花生", "生花生"], "cook_state": "raw"},
    "072016": {"name_zh": "白芝麻", "aliases": ["芝麻", "白芝麻"], "cook_state": "raw"},
    "192019": {"name_zh": "橄榄油", "aliases": ["橄榄油"], "cook_state": "ready"},
    "192007": {"name_zh": "花生油", "aliases": ["花生油"], "cook_state": "ready"},
    "192016": {"name_zh": "玉米油", "aliases": ["玉米油"], "cook_state": "ready"},
    "192014": {"name_zh": "色拉油", "aliases": ["色拉油", "植物油"], "cook_state": "ready"},
    "192017": {"name_zh": "芝麻油", "aliases": ["香油", "芝麻油"], "cook_state": "ready"},
    # extra staples display polish
    "045337": {"name_zh": "空心菜（生）", "aliases": ["蕹菜", "空心菜"], "cook_state": "raw"},
    "047301": {"name_zh": "生姜（生）", "aliases": ["姜", "生姜", "鲜姜"], "cook_state": "raw"},
    "043124": {"name_zh": "青椒（生）", "aliases": ["甜椒", "青椒", "灯笼椒"], "cook_state": "raw"},
    "081107": {
        "name_zh": "五花肉（生）",
        "aliases": ["软五花", "猪夹心", "五花肉", "猪肉（奶脯）"],
        "cook_state": "raw",
    },
    "046010": {"name_zh": "莲藕（生）", "aliases": ["藕", "莲藕"], "cook_state": "raw"},
    "064101": {"name_zh": "橙子（生）", "aliases": ["橙", "橙子"], "cook_state": "raw"},
    "031304": {"name_zh": "内酯豆腐", "aliases": ["内酯豆腐", "嫩豆腐"], "cook_state": "ready"},
    "045331": {"name_zh": "芹菜（生）", "aliases": ["芹菜", "芹菜茎"], "cook_state": "raw"},
}

# Explicit cn_v6 core whitelist only（宁缺毋滥，约 150～200；不含冷门/品牌变种）
# = CORE_OVERRIDES 中 core!=False 的条目 + 少量无 rename 的高频原型
CORE_WHITELIST: set[str] = {
    # meat / egg / seafood (from overrides)
    "091112",
    "091113",
    "091114",
    "091101x",
    "111101x",
    "111105",
    "111107",
    "114101",
    "112101",
    "112201",
    "082108x",
    "082101x",
    "082105",
    "082119",
    "082116",
    "081101x",
    "081102",
    "083101x",
    "122106",
    "122109",
    "122121",
    "122204",
    "121228",
    "121226",
    "121203",
    "121102",
    "121133",
    "121239",
    "121262",
    "124201x",
    "124111",
    "129001",
    "123004",
    # dairy / soy
    "101101x",
    "101152x",
    "101161x",
    "103001x",
    "103002",
    "104001",
    "104014",
    "105004",
    "102101x",
    "031301x",
    "031306",
    "031307",
    "031510x",
    "031405",
    "031305",
    "031506",
    "031101",
    # grains / tubers
    "012401x",
    "012001x",
    "012216",
    "012201",
    "012101",
    "011404x",
    "011301x",
    "011305x",
    "011201x",
    "019012",
    "019005",
    "019010",
    "015101",
    "015103",
    "021205",
    "021101",
    "021107",
    "047104",
    "013101",
    "022107",
    # fruit
    "065033",
    "061101x",
    "061201x",
    "062101x",
    "063101x",
    "066201x",
    "063910",
    "063909",
    "065011",
    "065002",
    "065023",
    "064302",
    "064301",
    "064303",
    "062902",
    "065017",
    "062301",
    # veg / mushroom
    "045217",
    "045216",
    "045301",
    "045333",
    "043119",
    "043208",
    "041201",
    "045101x",
    "045201",
    "043101x",
    "042120",
    "045125",
    "044301",
    "044101",
    "043213",
    "043221",
    "051019",
    "051008",
    "051014",
    "051051",
    "051015",
    "052002",
    "052008",
    "041101",
    "045123",
    # nuts / oils
    "071004",
    "071014",
    "071036",
    "071039",
    "072001",
    "072016",
    "192019",
    "192007",
    "192016",
    "192014",
    "192017",
    # —— extra everyday staples (push cn_v6 core into 150–200) ——
    "043124",  # 甜椒
    "043121",  # 小红尖辣椒（鲜）
    "044404",  # 韭菜
    "044206",  # 大葱
    "047301",  # 姜（鲜）
    "043218",  # 西葫芦
    "045337",  # 蕹菜（空心菜）— display cleaned below if overridden
    "045331",  # 芹菜（茎）
    "045317",  # 香菜（鲜）
    "045334",  # 油麦菜
    "045215",  # 芥蓝
    "045415",  # 芦笋（绿）
    "045120",  # 小白菜
    "043212",  # 苦瓜
    "043228",  # 丝瓜
    "046010",  # 藕
    "047203",  # 芋头
    "045401",  # 竹笋（鲜）
    "045404",  # 春笋（鲜）
    "046007",  # 茭白
    "042109",  # 毛豆
    "042106",  # 荷兰豆
    "042119",  # 豇豆
    "042202",  # 黄豆芽
    "042206",  # 绿豆芽
    "032101",  # 绿豆（干）
    "033101",  # 赤小豆（干）
    "031102",  # 黑豆（干）
    "031507",  # 腐竹
    "031304",  # 内酯豆腐
    "031509",  # 千张
    "051013",  # 木耳（干）
    "051001",  # 草菇
    "051010",  # 口蘑
    "051020",  # 香菇（干）
    "051024",  # 银耳（干）
    "052003",  # 海带
    "081214",  # 猪肝
    "081116",  # 猪蹄
    "081107",  # 猪肉（奶脯/软五花）
    "121111",  # 鲤鱼
    "121211",  # 大黄鱼
    "129008",  # 鱿鱼（鲜）
    "124108",  # 牡蛎
    "064101",  # 橙
    "062201",  # 李子
    "065010",  # 荔枝
    "065006",  # 桂圆
    "063201x",  # 石榴代表值
    "022201",  # 粉丝
    "022203",  # 粉条
    "192001",  # 菜籽油
    "044106",  # 青蒜/蒜苗
}

# Custom codes skipped to avoid core name / semantic duplicates with cn_v6
SKIP_CUSTOM_CODES: set[str] = {
    "C008",  # 脱脂牛奶 → 并入 纯牛奶（脱脂）
    "C032",  # 小米粥 → 保留国标 015103
    "C045",  # 白馒头 → 并入 馒头
}

# Names / substrings that should NEVER be core (noise / demote)
CORE_DENY_SUBSTR = (
    "香蕉苹果",
    "奶疙瘩",
    "酸奶疙瘩",
    "炸素虾",
    "配方奶粉",
    "儿童配方",
    "孕产妇",
    "中老年配方",
    "罐头",
    "脱水",
    "牌，",
    "牌）",
    "食品工业",
    "野生",
    "籽酱",
    "乌龟",
    "野兔",
    "华青鸡",
    "扒猪脸",
    "抗浪鱼",
    "口头鱼",
    "堤鱼",
    "印度苹果",
    "伏苹果",
    "倭锦苹果",
    "吊蛋",
    "子瓜",
    "乌塌菜",
    "大巢菜",
    "刺儿菜",
    "扁蓄菜",
    "垅船豆",
    "奶柿子",
    "焦克",
    "奶渣",
    "奶皮子",
    "奶豆腐",
    "大麻油",
    "雀巢",
    "丁桂鱼",
    "丁香鱼",
    "回头鱼",
    "刺泡鱼",
)


def _num(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def parse_sql(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    m = re.search(r"VALUES\s*(.*);", text, re.S)
    if not m:
        raise RuntimeError(f"VALUES block not found in {path}")
    body = m.group(1)
    rows: list[dict[str, Any]] = []
    i = 0
    while True:
        start = body.find("(", i)
        if start < 0:
            break
        in_str = False
        j = start + 1
        depth = 1
        while j < len(body) and depth:
            c = body[j]
            if c == "'":
                if in_str and j + 1 < len(body) and body[j + 1] == "'":
                    j += 2
                    continue
                in_str = not in_str
            elif not in_str:
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
            j += 1
        chunk = body[start + 1 : j - 1]
        fields: list[str] = []
        cur: list[str] = []
        in_str = False
        k = 0
        while k < len(chunk):
            c = chunk[k]
            if c == "'":
                if in_str and k + 1 < len(chunk) and chunk[k + 1] == "'":
                    cur.append("'")
                    k += 2
                    continue
                in_str = not in_str
                cur.append(c)
            elif c == "," and not in_str:
                fields.append("".join(cur).strip())
                cur = []
            else:
                cur.append(c)
            k += 1
        fields.append("".join(cur).strip())

        def unq(s: str) -> Any:
            s = s.strip()
            if s == "NULL":
                return None
            if s.startswith("'") and s.endswith("'"):
                return s[1:-1].replace("''", "'")
            try:
                return float(s) if "." in s else int(s)
            except ValueError:
                return s

        vals = [unq(f) for f in fields]
        i = j
        if len(vals) < 33:
            continue
        rows.append(
            {
                "food_code": str(vals[0]),
                "orig_category": vals[1] or "",
                "name_zh_raw": vals[2] or "",
                "energy_kcal": _num(vals[6]),
                "protein": _num(vals[8]),
                "fat": _num(vals[9]),
                "carb": _num(vals[10]),
                "fiber": _num(vals[11]),
                "sodium": _num(vals[25]),
                "gi": _num(vals[32]),
            }
        )
    return rows


_ALIAS_RE = re.compile(r"［([^］]+)］")
_PAREN_RE = re.compile(r"[（(]([^）)]+)[）)]")


def extract_bracket_aliases(raw: str) -> tuple[str, list[str]]:
    """Strip ［...］ aliases from name; return (name_without_brackets, aliases)."""
    aliases: list[str] = []
    for m in _ALIAS_RE.finditer(raw):
        chunk = m.group(1)
        for part in re.split(r"[、，,/]", chunk):
            part = part.strip()
            if part:
                aliases.append(part)
    name = _ALIAS_RE.sub("", raw).strip()
    return name, aliases


def clean_display_name(raw: str) -> str:
    name, _ = extract_bracket_aliases(raw)
    # Drop 代表值 noise
    name = name.replace("代表值，", "").replace("代表值,", "")
    name = re.sub(r"（代表值）", "", name)
    name = re.sub(r"\(代表值\)", "", name)
    name = re.sub(r"，代表值", "", name)
    name = re.sub(r",代表值", "", name)
    name = re.sub(r"代表值", "", name)
    name = re.sub(r"（+", "（", name)
    name = re.sub(r"）+", "）", name)
    name = re.sub(r"（\s*）", "", name)
    name = re.sub(r"\s+", "", name)
    return name.strip("，, ") or raw


def map_category(orig: str, name: str) -> str:
    o = orig or ""
    n = name or ""
    if o.startswith("谷类") or o.startswith("薯类"):
        return "主食谷薯"
    if o.startswith("畜肉") or o.startswith("禽肉") or o.startswith("蛋类") or o.startswith("鱼虾蟹贝"):
        return "肉蛋水产"
    if o.startswith("干豆") or o.startswith("乳类"):
        return "豆奶乳品"
    if o.startswith("蔬菜") or o.startswith("菌藻"):
        return "蔬菜菌菇"
    if o.startswith("水果"):
        return "水果"
    if o.startswith("坚果") or o.startswith("植物油") or o.startswith("动物油脂"):
        return "坚果油脂"
    # 其他 / fallback by name
    drink_kw = ("茶", "酒", "咖啡", "饮料", "可乐", "汁", "水", "啤酒", "葡萄酒")
    cooked_kw = ("方便面", "面包", "饼干", "糕", "点心", "汉堡", "披萨", "饺子", "包子")
    if any(k in n for k in drink_kw):
        return "饮品补剂"
    if any(k in n for k in cooked_kw):
        return "常见熟食外食"
    if "油" in n:
        return "坚果油脂"
    return "常见熟食外食"


def infer_cook_state(name: str, category: str) -> str:
    n = name
    if any(k in n for k in ("蒸", "煮", "烤", "炒", "酱", "卤", "熏", "炸", "熟", "水发")):
        return "cooked"
    if any(k in n for k in ("罐头", "即食")):
        return "ready"
    if category in ("豆奶乳品", "坚果油脂", "饮品补剂") and "粉" not in n:
        if any(k in n for k in ("奶", "酸奶", "奶酪", "黄油", "油", "茶", "酒", "咖啡", "豆浆")):
            return "ready"
    if "粉" in n and category in ("豆奶乳品", "饮品补剂", "主食谷薯"):
        return "raw"
    if category == "常见熟食外食":
        return "ready"
    return "raw"


def uniq_aliases(*groups: list[str], name_zh: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for g in groups:
        for a in g:
            a = a.strip()
            if not a or a == name_zh or a in seen:
                continue
            if len(a) > 40:
                continue
            seen.add(a)
            out.append(a)
    return out


def fill_macros(row: dict[str, Any]) -> dict[str, Any]:
    """Drop empty-kcal; fill missing P/F/C with 0."""
    kcal = row["energy_kcal"]
    if kcal is None:
        return {}
    protein = row["protein"] if row["protein"] is not None else 0.0
    fat = row["fat"] if row["fat"] is not None else 0.0
    carb = row["carb"] if row["carb"] is not None else 0.0
    gi = row["gi"]
    if gi is not None:
        gi = int(round(gi))
    return {
        "kcal": float(kcal),
        "protein_g": float(protein),
        "carb_g": float(carb),
        "fat_g": float(fat),
        "fiber_g": float(row["fiber"]) if row["fiber"] is not None else None,
        "gi": gi,
        "sodium_mg": float(row["sodium"]) if row["sodium"] is not None else None,
    }


# ---------------------------------------------------------------------------
# Icon matching
# ---------------------------------------------------------------------------
CATEGORY_FALLBACK_ICON = {
    "主食谷薯": "cooked_rice",
    "肉蛋水产": "cut_of_meat",
    "豆奶乳品": "glass_of_milk",
    "蔬菜菌菇": "leafy_green",
    "水果": "red_apple",
    "坚果油脂": "peanuts",
    "饮品补剂": "cup_with_straw",
    "常见熟食外食": "takeout_box",
}

# Priority: 成品形态 > 蛋奶饮品主食 > 叶菜/蔬果 > 生肉禽类. First match wins.
ICON_KEYWORD_RULES: list[tuple[str, str]] = [
    # —— 1) finished dishes / fast food ——
    ("汉堡", "hamburger"),
    ("板烧", "hamburger"),
    ("麦辣", "hamburger"),
    ("牛肉堡", "hamburger"),
    ("鸡腿堡", "hamburger"),
    ("沙拉", "green_salad"),
    ("牛肉面", "steaming_bowl"),
    ("拉面", "steaming_bowl"),
    ("炸酱面", "steaming_bowl"),
    ("热干面", "steaming_bowl"),
    ("刀削面", "steaming_bowl"),
    ("小面", "steaming_bowl"),
    ("面条", "steaming_bowl"),
    ("挂面", "steaming_bowl"),
    ("米粉", "steaming_bowl"),
    ("米线", "steaming_bowl"),
    ("河粉", "steaming_bowl"),
    ("螺蛳粉", "steaming_bowl"),
    ("凉皮", "steaming_bowl"),
    ("通心粉", "spaghetti"),
    ("意面", "spaghetti"),
    ("炒饭", "cooked_rice"),
    ("盖浇饭", "bento_box"),
    ("盖饭", "bento_box"),
    ("煲仔饭", "bento_box"),
    ("黄焖鸡", "bento_box"),
    ("猪脚饭", "bento_box"),
    ("鸡腿饭", "bento_box"),
    ("米饭", "cooked_rice"),
    ("小笼", "dumpling"),
    ("包子", "dumpling"),
    ("水饺", "dumpling"),
    ("蒸饺", "dumpling"),
    ("锅贴", "dumpling"),
    ("饺子", "dumpling"),
    ("馄饨", "dumpling"),
    ("烧麦", "dumpling"),
    ("汤圆", "dumpling"),
    ("粽", "dumpling"),
    ("荞麦面", "steaming_bowl"),
    ("蛋白棒", "chocolate_bar"),
    ("番茄炒蛋", "shallow_pan_of_food"),
    ("辣椒炒肉", "shallow_pan_of_food"),
    ("青椒肉丝", "shallow_pan_of_food"),
    ("鱼香肉丝", "shallow_pan_of_food"),
    ("宫保鸡丁", "shallow_pan_of_food"),
    ("回锅肉", "shallow_pan_of_food"),
    ("红烧肉", "shallow_pan_of_food"),
    ("鱼香", "shallow_pan_of_food"),
    ("宫保", "shallow_pan_of_food"),
    ("炒肉", "shallow_pan_of_food"),
    ("炒蛋", "shallow_pan_of_food"),
    ("炒菜", "shallow_pan_of_food"),
    ("麻婆豆腐", "shallow_pan_of_food"),
    ("家常豆腐", "shallow_pan_of_food"),
    ("水煮牛肉", "pot_of_food"),
    ("水煮鱼", "pot_of_food"),
    ("酸菜鱼", "pot_of_food"),
    ("麻辣烫", "pot_of_food"),
    ("火锅", "pot_of_food"),
    ("蛋花汤", "pot_of_food"),
    ("排骨汤", "pot_of_food"),
    ("蛋汤", "pot_of_food"),
    ("紫菜汤", "pot_of_food"),
    ("汤", "pot_of_food"),
    ("粥", "bowl_with_spoon"),
    ("寿司", "sushi"),
    ("薯条", "french_fries"),
    ("披萨", "pizza"),
    ("比萨", "pizza"),
    ("热狗", "hot_dog"),
    ("三明治", "sandwich"),
    ("馒头", "steaming_bowl"),
    ("面包", "bread"),
    ("吐司", "bread"),
    ("贝果", "bagel"),
    ("百吉", "bagel"),
    ("油条", "baguette_bread"),
    ("煎饼", "pancakes"),
    ("手抓饼", "flatbread"),
    ("肉夹馍", "stuffed_flatbread"),
    ("饼", "flatbread"),
    # —— 2) drinks / supplements (before 燕麦/椰子/鸡) ——
    ("拿铁", "hot_beverage"),
    ("美式", "hot_beverage"),
    ("黑咖啡", "hot_beverage"),
    ("咖啡", "hot_beverage"),
    ("奶茶", "bubble_tea"),
    ("柠檬茶", "cup_with_straw"),
    ("蛋白粉", "glass_of_milk"),
    ("乳清蛋白", "glass_of_milk"),
    ("酪蛋白粉", "glass_of_milk"),
    ("乳清", "glass_of_milk"),
    ("电解质", "cup_with_straw"),
    ("气泡水", "cup_with_straw"),
    ("可乐鸡翅", "poultry_leg"),  # before 可乐
    ("可乐", "cup_with_straw"),
    ("雪碧", "cup_with_straw"),
    ("果汁", "cup_with_straw"),
    ("椰子水", "cup_with_straw"),
    ("豆浆", "beverage_box"),
    ("啤酒", "beer_mug"),
    ("红酒", "wine_glass"),
    ("葡萄酒", "wine_glass"),
    ("白酒", "sake"),
    ("黄酒", "sake"),
    ("茶叶蛋", "egg"),  # before 茶
    ("茶", "teacup_without_handle"),
    # —— 3) eggs BEFORE poultry 「鸡」 ——
    ("水煮蛋清", "egg"),
    ("水煮蛋", "egg"),
    ("卤蛋", "egg"),
    ("鸡蛋白", "egg"),
    ("蛋清", "egg"),
    ("鸡蛋黄", "egg"),
    ("蛋黄", "egg"),
    ("鸡蛋", "egg"),
    ("鸭蛋", "egg"),
    ("鹌鹑蛋", "egg"),
    ("皮蛋", "egg"),
    ("松花蛋", "egg"),
    ("煎蛋", "cooking"),
    ("荷包蛋", "cooking"),
    # —— 4) tofu / dry beans (before dairy fallback glass_of_milk) ——
    ("豆腐脑", "pot_of_food"),
    ("豆腐干", "bento_box"),
    ("豆腐", "bento_box"),
    ("豆干", "bento_box"),
    ("腐竹", "bento_box"),
    ("绿豆芽", "leafy_green"),
    ("黄豆芽", "leafy_green"),
    ("豆芽", "leafy_green"),
    ("赤小豆", "peanuts"),
    ("绿豆", "peanuts"),
    ("红豆", "peanuts"),
    ("黑豆", "peanuts"),
    ("黄豆", "peanuts"),
    # —— 5) leafy greens BEFORE generic 「油→butter」 ——
    ("油麦菜", "leafy_green"),
    ("蚝油生菜", "leafy_green"),
    ("油菜", "leafy_green"),
    ("红薯叶", "leafy_green"),
    ("甘薯叶", "leafy_green"),
    ("菜叶", "leafy_green"),
    ("生菜", "leafy_green"),
    ("菠菜", "leafy_green"),
    ("白菜", "leafy_green"),
    ("青菜", "leafy_green"),
    ("包菜", "leafy_green"),
    ("卷心菜", "leafy_green"),
    # —— 6) dairy / grains staples ——
    ("牛奶", "glass_of_milk"),
    ("婴儿配方", "baby_bottle"),
    ("婴幼儿", "baby_bottle"),
    ("婴儿奶粉", "baby_bottle"),
    ("全脂奶粉", "glass_of_milk"),
    ("低脂奶粉", "glass_of_milk"),
    ("脱脂奶粉", "glass_of_milk"),
    ("中老年", "glass_of_milk"),
    ("奶粉", "glass_of_milk"),  # 非婴幼儿默认成人奶粉
    ("酸奶", "custard"),
    ("希腊酸奶", "custard"),
    ("奶酪", "cheese_wedge"),
    ("芝士", "cheese_wedge"),
    ("干酪", "cheese_wedge"),
    ("黄油", "butter"),
    ("奶油", "butter"),
    ("燕麦", "bowl_with_spoon"),
    ("麦片", "bowl_with_spoon"),
    ("大米", "sheaf_of_rice"),
    ("稻米", "sheaf_of_rice"),
    ("糙米", "sheaf_of_rice"),
    ("糯米", "sheaf_of_rice"),
    ("饭团", "rice_ball"),
    # —— 7) poultry / meat / seafood (after eggs) ——
    ("鸡胸", "poultry_leg"),
    ("鸡腿", "poultry_leg"),
    ("鸡翅", "poultry_leg"),
    ("鸡肉", "poultry_leg"),
    ("扒鸡", "poultry_leg"),
    ("白切鸡", "poultry_leg"),
    ("口水鸡", "poultry_leg"),
    ("鸭", "poultry_leg"),
    ("火鸡", "poultry_leg"),
    ("鸡", "poultry_leg"),
    ("培根", "bacon"),
    ("五花", "bacon"),
    ("牛排", "cut_of_meat"),
    ("牛肉", "cut_of_meat"),
    ("牛腩", "cut_of_meat"),
    ("牛腱", "cut_of_meat"),
    ("牛里脊", "cut_of_meat"),
    ("猪肉", "cut_of_meat"),
    ("排骨", "meat_on_bone"),
    ("羊排", "meat_on_bone"),
    ("羊肉", "cut_of_meat"),
    ("里脊", "cut_of_meat"),
    ("肉丝", "cut_of_meat"),
    ("肉片", "cut_of_meat"),
    ("酱牛肉", "cut_of_meat"),
    ("三文鱼", "fish"),
    ("鲑", "fish"),
    ("鲈鱼", "fish"),
    ("带鱼", "fish"),
    ("草鱼", "fish"),
    ("鲫鱼", "fish"),
    ("鳕鱼", "fish"),
    ("金枪鱼", "fish"),
    ("鱼", "fish"),
    ("炸虾", "fried_shrimp"),
    ("基围虾", "shrimp"),
    ("对虾", "shrimp"),
    ("虾仁", "shrimp"),
    ("虾", "shrimp"),
    ("蟹", "crab"),
    ("龙虾", "lobster"),
    ("鱿鱼", "squid"),
    ("墨鱼", "squid"),
    ("牡蛎", "oyster"),
    ("生蚝", "oyster"),
    ("扇贝", "oyster"),
    ("蛤", "oyster"),
    ("海参", "oden"),
    # —— 8) veg / fruit ——
    ("香蕉苹果", "red_apple"),
    ("苹果", "red_apple"),
    ("青苹果", "green_apple"),
    ("香蕉", "banana"),
    ("西瓜", "watermelon"),
    ("葡萄柚", "tangerine"),
    ("西柚", "tangerine"),
    ("葡萄", "grapes"),
    ("草莓", "strawberry"),
    ("蓝莓", "blueberries"),
    ("樱桃", "cherries"),
    ("车厘子", "cherries"),
    ("核桃", "chestnut"),  # before 桃
    ("桃", "peach"),
    ("芒果", "mango"),
    ("菠萝", "pineapple"),
    ("椰子", "coconut"),
    ("猕猴桃", "kiwi_fruit"),
    ("奇异果", "kiwi_fruit"),
    ("柠檬", "lemon"),
    ("橙", "tangerine"),
    ("橘", "tangerine"),
    ("柑", "tangerine"),
    ("柚", "tangerine"),
    ("梨", "pear"),
    ("哈密瓜", "melon"),
    ("甜瓜", "melon"),
    ("牛油果", "avocado"),
    ("西兰花", "broccoli"),
    ("绿菜花", "broccoli"),
    ("菜花", "broccoli"),
    ("花椰菜", "broccoli"),
    ("叶", "leafy_green"),
    ("番茄", "tomato"),
    ("西红柿", "tomato"),
    ("黄瓜", "cucumber"),
    ("胡萝卜", "carrot"),
    ("茄子", "eggplant"),
    ("青椒", "bell_pepper"),
    ("彩椒", "bell_pepper"),
    ("辣椒", "hot_pepper"),
    ("洋葱", "onion"),
    ("大蒜", "garlic"),
    ("蒜蓉", "garlic"),
    ("蒜", "garlic"),
    ("蘑菇", "mushroom"),
    ("香菇", "mushroom"),
    ("金针菇", "mushroom"),
    ("平菇", "mushroom"),
    ("杏鲍菇", "mushroom"),
    ("木耳", "mushroom"),
    ("海带", "leafy_green"),
    ("紫菜", "leafy_green"),
    ("红薯", "roasted_sweet_potato"),
    ("甘薯", "roasted_sweet_potato"),
    ("地瓜", "roasted_sweet_potato"),
    ("土豆", "potato"),
    ("马铃薯", "potato"),
    ("玉米", "ear_of_corn"),
    # —— 9) nuts / oils / misc（「油」必须垫底，避免撞油麦菜/油菜/蚝油生菜）——
    ("杏仁", "peanuts"),
    ("腰果", "peanuts"),
    ("开心果", "peanuts"),
    ("花生", "peanuts"),
    ("芝麻", "peanuts"),
    ("瓜子", "peanuts"),
    ("橄榄油", "olive"),
    ("油", "butter"),
    ("冰淇淋", "ice_cream"),
    ("巧克力", "chocolate_bar"),
    ("饼干", "cookie"),
    ("蛋糕", "shortcake"),
    ("月饼", "moon_cake"),
    ("蜂蜜", "honey_pot"),
    ("盐", "salt"),
    ("糖", "candy"),
    ("爆米花", "popcorn"),
]


def available_icons() -> set[str]:
    if not ICON_DIR.exists():
        return set()
    return {p.stem for p in ICON_DIR.glob("*.webp")}


def match_icon(name_zh: str, aliases: list[str], category: str, icons: set[str]) -> str:
    # Prefer display name so alias noise (e.g. 西红柿 on 奶柿子) cannot override finished forms
    for text in (name_zh, " ".join(aliases)):
        for kw, key in ICON_KEYWORD_RULES:
            if kw in text and key in icons:
                return key
    fb = CATEGORY_FALLBACK_ICON.get(category, "takeout_box")
    if fb in icons:
        return fb
    if icons:
        return sorted(icons)[0]
    return fb


def _override_wants_core(code: str, ov: dict[str, Any] | None) -> bool:
    if ov is not None and ov.get("core") is False:
        return False
    return code in CORE_WHITELIST


def build_seed(sql_path: Path) -> list[dict[str, Any]]:
    raw_rows = parse_sql(sql_path)
    icons = available_icons()
    if not icons:
        print("WARNING: no icons in", ICON_DIR, "- run fetch_food_3d_icons.py first")

    gb_items: list[dict[str, Any]] = []
    dropped_empty = 0
    filled_pfc = 0

    for row in raw_rows:
        macros = fill_macros(row)
        if not macros:
            dropped_empty += 1
            continue
        if row["protein"] is None or row["fat"] is None or row["carb"] is None:
            filled_pfc += 1

        raw_name = row["name_zh_raw"]
        # Drop junk rows: zero/near-zero energy with no macros (unless known zero-cal drink)
        zero_drink = any(k in raw_name for k in ("白开水", "黑咖啡", "无糖茶", "茶水"))
        macro_sum = macros["protein_g"] + macros["carb_g"] + macros["fat_g"]
        if not zero_drink and (macros["kcal"] <= 0 or (macro_sum <= 0 and macros["kcal"] < 5)):
            dropped_empty += 1
            continue
        bracket_aliases: list[str]
        base_name, bracket_aliases = extract_bracket_aliases(raw_name)
        ov = CORE_OVERRIDES.get(row["food_code"])
        if ov:
            name_zh = ov["name_zh"]
            cook_state = ov["cook_state"]
            extra_aliases = list(ov.get("aliases") or [])
        else:
            name_zh = clean_display_name(raw_name)
            # light humanize: keep parentheses content except fatNg markers
            name_zh = re.sub(r"，?fat\d+g", "", name_zh)
            name_zh = re.sub(r"（\s*）", "", name_zh).strip() or base_name
            cook_state = infer_cook_state(name_zh, map_category(row["orig_category"], name_zh))
            extra_aliases = []
            # keep original raw (without brackets) as alias if different
            cleaned_base = clean_display_name(base_name)
            if cleaned_base and cleaned_base != name_zh:
                extra_aliases.append(cleaned_base)

        category = map_category(row["orig_category"], name_zh)
        if ov:
            # re-map using override name
            category = map_category(row["orig_category"], name_zh)

        aliases = uniq_aliases(bracket_aliases, extra_aliases, name_zh=name_zh)
        # Oral aliases only when display name is the token itself or token+（…）
        oral_tokens = ("香蕉", "苹果", "米饭", "鸡蛋", "酸奶", "牛奶", "豆腐", "虾", "牛肉", "西红柿", "番茄")
        for tok in oral_tokens:
            if name_zh == tok or name_zh.startswith(tok + "（") or name_zh.startswith(tok + "("):
                aliases = uniq_aliases(aliases, [tok], name_zh=name_zh)

        denied = any(d in raw_name or d in name_zh for d in CORE_DENY_SUBSTR)
        is_core = (not denied) and _override_wants_core(row["food_code"], ov)
        item = {
            "food_code": row["food_code"],
            "name_zh": name_zh,
            "aliases": aliases,
            "category": category,
            "cook_state": cook_state,
            **macros,
            "is_core": is_core,
            "icon_key": "",
            "source": "cn_v6",
            "_raw_name": raw_name,
        }
        gb_items.append(item)

    # Deduplicate cn_v6 core by name_zh (keep first / whitelist order)
    seen_core_names: set[str] = set()
    for it in gb_items:
        if not it["is_core"]:
            continue
        if it["name_zh"] in seen_core_names:
            it["is_core"] = False
            continue
        seen_core_names.add(it["name_zh"])

    # Custom core foods (skip semantic duplicates with GB core)
    custom_items: list[dict[str, Any]] = []
    skipped_custom = 0
    for f in CUSTOM_CORE_FOODS:
        code = f["food_code"]
        name_zh = f["name_zh"]
        if code in SKIP_CUSTOM_CODES or f.get("_skip_duplicate") or name_zh in seen_core_names:
            skipped_custom += 1
            continue
        item = {
            "food_code": code,
            "name_zh": name_zh,
            "aliases": list(f.get("aliases") or []),
            "category": f["category"],
            "cook_state": f["cook_state"],
            "kcal": float(f["kcal"]),
            "protein_g": float(f["protein_g"]),
            "carb_g": float(f["carb_g"]),
            "fat_g": float(f["fat_g"]),
            "fiber_g": f.get("fiber_g"),
            "gi": f.get("gi"),
            "sodium_mg": f.get("sodium_mg"),
            "is_core": True,
            "icon_key": "",
            "source": "custom_core",
        }
        custom_items.append(item)
        seen_core_names.add(name_zh)

    all_items = gb_items + custom_items
    print(f"skipped_custom_dupes={skipped_custom}")

    def _is_alcohol_name(name: str, aliases: list[str]) -> bool:
        blob = name + "".join(aliases)
        return any(k in blob for k in ("啤酒", "红酒", "葡萄酒", "白酒", "黄酒", "米酒", "清酒"))

    # Reconcile 4-4-9 for GB rows outside high-fiber / alcohol exemptions
    reconciled = 0
    for it in all_items:
        kcal = float(it["kcal"])
        if kcal <= 0:
            continue
        exp = it["protein_g"] * 4 + it["carb_g"] * 4 + it["fat_g"] * 9
        rel = abs(exp - kcal) / kcal
        if rel <= 0.20:
            continue
        fiber = it.get("fiber_g")
        if fiber is not None and float(fiber) >= 5:
            continue
        if _is_alcohol_name(it["name_zh"], it.get("aliases") or []):
            continue
        new_kcal = round(exp)
        if new_kcal <= 0:
            continue
        it["kcal"] = float(new_kcal)
        reconciled += 1
    print(f"reconciled_kcal_to_4_4_9={reconciled}")

    # Assign icons & default servings (SSOT with app.services.food_servings)
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))
    from app.services.food_servings import infer_default_servings

    for it in all_items:
        it["icon_key"] = match_icon(it["name_zh"], it["aliases"], it["category"], icons)
        sv = infer_default_servings(it["name_zh"], it["category"], cook_state=it["cook_state"])
        if sv:
            it["servings"] = sv
        it.pop("_raw_name", None)

    # Stable sort: core first, then by category, name
    all_items.sort(key=lambda x: (not x["is_core"], x["category"], x["name_zh"], x["food_code"]))

    print(
        f"SQL rows parsed={len(raw_rows)} dropped_empty_kcal={dropped_empty} "
        f"filled_pfc_nulls={filled_pfc} gb={len(gb_items)} "
        f"core_gb={sum(1 for x in gb_items if x['is_core'])} "
        f"custom={len(custom_items)} total={len(all_items)} "
        f"core_total={sum(1 for x in all_items if x['is_core'])}"
    )
    return all_items


def main() -> int:
    sql_path = DEFAULT_SQL if DEFAULT_SQL.exists() else FALLBACK_SQL
    if not sql_path.exists():
        print("ERROR: chinese_foods.sql not found", file=sys.stderr)
        return 1
    print("Reading", sql_path)
    items = build_seed(sql_path)
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "source": "china_food_composition_v6 + custom_core",
        "count": len(items),
        "core_count": sum(1 for x in items if x["is_core"]),
        "items": items,
    }
    OUT_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("Wrote", OUT_JSON, f"({OUT_JSON.stat().st_size/1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
