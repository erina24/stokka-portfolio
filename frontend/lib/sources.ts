// 情報の出典(UI-014)に並べる中身。画面に出している数字・案内の「もと」をまとめる
// - 国の資料は、出典と参照日、「加工して作成」を書く(要件定義 10章・11/16 合意)
// - 資料の文章や表はそのまま載せず、自分たちの言葉で書く(11/11 ひとみの方針)
// - 参照日:URL を開いて中身を確かめた日。資料を見直したら、ここを直す

export type Source = { title: string; publisher: string; url: string };
export type SourceSection = {
  heading: string;
  // アプリでの使い方(自分たちの言葉)
  usage: string;
  sources: Source[];
  // 国の資料を元に、チームで計算・言いかえたとき true
  processed: boolean;
};

export const REFERENCE_DATE = "2026年12月4日";

export const SOURCE_SECTIONS: SourceSection[] = [
  {
    heading: "水の備え",
    usage:
      "飲み水と調理の水を合わせて、家族1人につき1日3Lを目安にし、3日分を出しています。0〜2歳の子も1人として数えます。湯せんや、食べ物・食器を洗う水は別に用意してください。",
    sources: [
      {
        title: "災害に対するご家庭での備え",
        publisher: "首相官邸",
        url: "https://www.kantei.go.jp/jp/headline/bousai/sonae.html",
      },
      {
        title: "大事な水、どうやって備えますか?",
        publisher: "農林水産省",
        url: "https://www.maff.go.jp/j/zyukyu/foodstock/imadoki/imadoki02_10.html",
      },
    ],
    processed: true,
  },
  {
    heading: "子どもの量の数え方",
    usage:
      "ごはんの量は、大人を1人分、3歳〜小学生を0.8人分、0〜2歳を0人分として数えています。東京備蓄ナビの計算結果を参考に、チームで決めた数え方です(東京都が決めた数ではありません)。",
    sources: [
      {
        title: "東京備蓄ナビ",
        publisher: "東京都(東京都防災ホームページ)",
        url: "https://www.bichiku.metro.tokyo.lg.jp/",
      },
    ],
    // 東京都のページは複製・転用ができないので、中身は使わず「参考」にとどめる(11/11 利用規約を確認)
    processed: false,
  },
  {
    heading: "備蓄の目安とおすすめの備蓄",
    usage:
      "水・主食・主菜・副菜・そのまま食べられる物のグループや、おすすめの品物は、国の資料の分け方を参考に、チームで仮に決めた基準です。",
    sources: [
      {
        title: "災害時に備えた食品ストックガイド",
        publisher: "農林水産省",
        url: "https://www.maff.go.jp/j/zyukyu/foodstock/guidebook.html",
      },
    ],
    processed: true,
  },
  {
    heading: "赤ちゃん(0〜2歳)の備え",
    usage:
      "ミルクや離乳食は手に入りにくくなることがあるため、離乳食は2週間分あると安心、という考え方を参考にしています。ミルクの量は商品の表示を確かめてください。",
    sources: [
      {
        title: "aff 2026年3月号 要配慮者と単身者の食品ストックガイド",
        publisher: "農林水産省",
        url: "https://www.maff.go.jp/j/pr/aff/2603/spe1_02.html",
      },
    ],
    processed: true,
  },
  {
    heading: "苦手な物の候補(アレルギー表示の品目)",
    usage:
      "苦手な物の候補には、食物アレルギー表示の対象の品目を入れています。このアプリはアレルギーには対応していません。原材料表示を必ず確かめてください。",
    sources: [
      {
        title: "食物アレルギー表示制度における消費者庁の取組(令和8年5月)",
        publisher: "消費者庁",
        url: "https://www.mhlw.go.jp/content/10905000/001704059.pdf",
      },
    ],
    processed: false,
  },
  {
    heading: "レシピと停電のときの案内",
    usage:
      "レシピと、開けた缶の残りなど停電のときの案内は、国や自治体の資料を参考に、チームで作りました。",
    sources: [
      {
        title: "家庭備蓄ポータル",
        publisher: "農林水産省",
        url: "https://www.maff.go.jp/j/zyukyu/foodstock/",
      },
    ],
    processed: true,
  },
];
