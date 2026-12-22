// プランの画面の「今月の利用」(UI-011・画面設計 v0.5・モック v1.0)
// - GET /v1/billing/usage の答えを、画面に出す行に直す(画面に上限の数字は書かない)
// - お試し中の写真は「今日」の回数なので、ラベルを書き分ける(Claude の案)

export type UsageItem = {
  period: "day" | "month"; // day=お試し中の写真(今日の回数)/month=それ以外(今月の回数)
  limit: number;
  used: number; // 確定した回数(処理中の予約は入れない)
  remaining: number;
};

export type Usage = {
  photo: UsageItem;
  recipe: UsageItem;
};

export type UsageLine = {
  label: string;
  count: number;
};

// 例:[{ label: "写真", count: 4 }, { label: "レシピの提案", count: 12 }]
export function usageLines(usage: Usage): UsageLine[] {
  return [
    { label: usage.photo.period === "day" ? "写真(今日)" : "写真", count: usage.photo.used },
    { label: "レシピの提案", count: usage.recipe.used },
  ];
}

// お試し中の写真の上限(1日〇回)。数字は画面に書かず、今月の利用の API の limit から出す(#103 ぱんさんの指摘)
// お試し中でない(写真が月で数える)・読みこめなかったときは null
export function trialDailyPhotoLimit(usage: Usage | null): number | null {
  return usage !== null && usage.photo.period === "day" ? usage.photo.limit : null;
}

// プランの画面のお試しの案内の後ろ半分
export function trialPlanNote(usage: Usage | null): string {
  const limit = trialDailyPhotoLimit(usage);
  return limit === null
    ? "写真の読み取りも、有料の機能も使えます。"
    : `写真は1日${limit}回まで、有料の機能も使えます。`;
}

// 家族の条件を保存したあとの、お試しの案内
export function trialWelcomeNote(usage: Usage | null): string {
  const limit = trialDailyPhotoLimit(usage);
  return limit === null
    ? "お試し期間(登録から2週間)は、写真の読み取りを多めに使えます。まとめて登録してみましょう。"
    : `お試し期間(登録から2週間)は、写真を1日${limit}回まで使えます。まとめて登録してみましょう。`;
}

// のこり回数のお知らせ(#41・12/16 決定)
// - 写真:いつも出す。お試し中は「お試し期間中｜今日のこり〇回」、お試しのあとは「今月のこり〇回」(12/9)
// - レシピの提案(今日のごはん・災害時のメニュー):のこりが上限の10分の1以下になったら出す
//   (無料 月30回 → のこり3回から/ライト 月60回 → のこり6回から。お試し中も出す)
// - 出さないときは null
export function usageNotice(usage: Usage | null, kind: "photo" | "recipe"): string | null {
  if (usage === null) return null;
  const item = usage[kind];
  if (item.limit <= 0) return null;
  const remaining = Math.max(item.remaining, 0);
  if (kind === "photo") {
    return item.period === "day"
      ? `お試し期間中｜今日のこり${remaining}回`
      : `今月のこり${remaining}回`;
  }
  return remaining <= Math.ceil(item.limit / 10) ? `今月のこり${remaining}回` : null;
}
