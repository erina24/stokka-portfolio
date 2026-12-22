import type { RemainingLevel, StockOptions } from "./types";

// お試し(mock)モードで使う選択肢。
// code と名前は DB の初期データ(DB設計 v0.3 の 4-6・4-7、alembic 0003)と同じにしています。
// api モードの登録画面では使わない(GET /v1/stock-options で受け取った値だけを使う。
// 取れなかったときにこちらへ切りかえると、DB にない code を送ってしまうため)。
// 一覧の表示名には、API から取れなかったときだけ使う(送る値ではないため)。
export const FALLBACK_OPTIONS: StockOptions = {
  major_categories: [
    { code: "staple", label: "主食" },
    { code: "fish", label: "魚" },
    { code: "meat", label: "肉" },
    { code: "vegetable", label: "野菜" },
    { code: "retort", label: "レトルト・ルゥ" },
    { code: "soup", label: "スープ・汁物" },
    { code: "fruit", label: "果物" },
    { code: "drinks", label: "水・飲み物" },
    { code: "baby", label: "ミルク・離乳食(0〜2歳)" },
    { code: "other", label: "そのほか" },
  ],
  minor_categories: [
    { major_code: "staple", code: "packaged_rice", label: "パックご飯" },
    { major_code: "staple", code: "alpha_rice", label: "アルファ米" },
    { major_code: "staple", code: "portable_onigiri", label: "携帯おにぎり" },
    { major_code: "staple", code: "rice", label: "米" },
    { major_code: "staple", code: "emergency_bread", label: "非常用パン・乾パン" },
    { major_code: "staple", code: "rice_porridge", label: "おかゆ" },
    { major_code: "staple", code: "dried_noodles", label: "乾麺" },
    { major_code: "staple", code: "flour_and_mochi", label: "粉・もち" },
    { major_code: "staple", code: "instant_noodles", label: "インスタント麺" },
    { major_code: "staple", code: "cereal_and_oatmeal", label: "シリアル・オートミール" },
    { major_code: "staple", code: "frozen_staples", label: "冷凍・チルドの主食" },
    { major_code: "fish", code: "canned_fish_in_oil", label: "魚の缶詰(油漬)" },
    { major_code: "fish", code: "canned_fish_seasoned", label: "魚の缶詰(味付け)" },
    { major_code: "fish", code: "canned_fish_in_water", label: "魚の缶詰(水煮)" },
    { major_code: "meat", code: "canned_and_processed_meat", label: "肉の缶詰・加工品" },
    { major_code: "meat", code: "frozen_meat_dishes", label: "冷凍の肉のおかず" },
    { major_code: "vegetable", code: "canned_beans", label: "豆の缶詰" },
    { major_code: "vegetable", code: "canned_vegetables", label: "野菜の缶詰" },
    { major_code: "vegetable", code: "vegetable_juice", label: "野菜ジュース" },
    { major_code: "vegetable", code: "shelf_stable_vegetables", label: "常温野菜" },
    { major_code: "retort", code: "retort_curry", label: "レトルトカレー・ハヤシ・シチュー" },
    { major_code: "retort", code: "retort_donburi", label: "レトルト丼の具" },
    { major_code: "retort", code: "retort_side_dishes", label: "レトルトおかず" },
    { major_code: "retort", code: "pasta_sauce", label: "パスタソース" },
    { major_code: "retort", code: "roux", label: "ルゥ" },
    { major_code: "soup", code: "soup_and_miso_soup", label: "スープ・みそ汁" },
    { major_code: "fruit", code: "canned_fruit", label: "果物の缶詰" },
    { major_code: "drinks", code: "drinking_water", label: "水" },
    { major_code: "drinks", code: "tea_and_drinks", label: "お茶・飲み物" },
    { major_code: "baby", code: "infant_formula", label: "ミルク" },
    { major_code: "baby", code: "baby_food", label: "離乳食" },
    { major_code: "other", code: "dried_foods", label: "乾物" },
    { major_code: "other", code: "long_life_milk_and_soy_milk", label: "ロングライフ牛乳・豆乳" },
    { major_code: "other", code: "nutrition_supplements", label: "栄養補助食品" },
    { major_code: "other", code: "furikake", label: "ふりかけ" },
    { major_code: "other", code: "snacks", label: "お菓子" },
  ],
  units: [
    { code: "can", label: "缶" },
    { code: "bag", label: "袋" },
    { code: "piece", label: "個" },
    { code: "bottle", label: "本" },
    { code: "pack", label: "パック" },
    { code: "box", label: "箱" },
    { code: "meal", label: "食" },
  ],
  storage_locations: [
    { code: "kitchen", label: "キッチン" },
    { code: "pantry", label: "パントリー" },
    { code: "closet", label: "押し入れ" },
    { code: "entrance", label: "玄関" },
    { code: "fridge", label: "冷蔵庫" },
    { code: "freezer", label: "冷凍庫" },
    { code: "other", label: "その他" },
  ],
};

// 大袋の残量。登録のときは full・half・low の3つだけ(empty は「作った」のあとの更新だけ)
export const REMAINING_LABELS: Record<RemainingLevel, string> = {
  full: "未開封・たっぷり",
  half: "半分",
  low: "少し",
  empty: "なくなった",
};
export const REMAINING_ON_CREATE: RemainingLevel[] = ["full", "half", "low"];

export function labelOf(list: { code: string; label: string }[], code: string | null) {
  if (code === null) return null;
  return list.find((o) => o.code === code)?.label ?? code;
}
