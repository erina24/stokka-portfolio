"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { clearDraft, readFoodDraft, saveFoodDraft } from "@/components/onboarding/drafts";
import { OnboardingProgress } from "@/components/onboarding/OnboardingProgress";
import { useOnboarding } from "@/components/onboarding/useOnboarding";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, STOCK_API_MODE, stockApi } from "@/lib/stock/api";
import { todayInTokyo } from "@/lib/stock/expiry";
import {
  EMPTY_FORM,
  formWithPhotoCandidate,
  type FormErrors,
  type StockForm,
} from "@/lib/stock/form";
import { FALLBACK_OPTIONS, REMAINING_LABELS, REMAINING_ON_CREATE } from "@/lib/stock/options";
import type { Stock, StockCreate, StockOptions } from "@/lib/stock/types";
import { templateToForm, withTemplate } from "@/lib/stock/templates";
import { fetchStockTemplates } from "@/lib/stock/templates-api";
import { mapStockFormErrors, toStockCreateRequestFromForm } from "@/lib/stocks/stock-form-payload";
import { scanErrorMessage, scanStockPhotos, type CandidateField } from "@/lib/stockScan";
import { tagsOf, withTags } from "@/lib/stock/tags";
import { stockToForm, toStockEditRequest, toStockPatch } from "@/lib/stock/edit";
import { Icon } from "../Icon";
import { TagField } from "./TagField";
import { Button, Card, LoadingStatus } from "@/components/shared-ui/primitives";
import sharedStyles from "@/components/shared-ui/shared-ui.module.css";
import { PhotoPicker } from "./photo/PhotoPicker";
import { UsageNotice } from "@/components/usage/UsageNotice";
import registrationStyles from "./photo/registration.module.css";

// API のエラー項目名 → 画面の入力欄
const FIELD_FROM_API: Record<string, keyof FormErrors> = {
  name: "name",
  category_major_code: "category_major_code",
  category_major_custom: "category_major_custom",
  category_minor_code: "category_minor_code",
  quantity_type: "quantity_type",
  quantity: "quantity",
  unit_code: "unit_code",
  remaining_level: "remaining_level",
  expires_on: "expiry",
  expiry_precision: "expiry",
  expiry_type: "expiry_type",
  storage_location_code: "storage_location_code",
  content_amount: "content_amount",
  content_unit: "content_amount",
};

// 画面に欄がない項目のエラーを出すときの名前
const FIELD_LABELS: Record<string, string> = {
  tags: "タグ",
  category_minor_code: "小分類",
};

// API の項目名は "body.quantity" のように前に場所がつくことがあるので、最後の部分だけ使う。
// タグは "tags[1]" のように何番目かがつくので、それも外す
function apiFieldName(field: string): string {
  return (field.split(".").pop() ?? field).replace(/\[\d+\]$/, "");
}

// 保存がうまくいかなかったときの、画面に出すお知らせ
type SaveProblem =
  | { kind: "message"; text: string } // ふつうのエラー(入力のまちがいなど)
  | { kind: "login" } // 401:ログインが切れた → ログイン画面へ
  | { kind: "unknown" }; // 通信が切れた・サーバーのエラー:保存できたか分からない

/** API のエラーから、画面に出すお知らせを決める(PR #65 ゆりさんの再レビュー④⑤) */
function problemOf(e: unknown): SaveProblem {
  if (e instanceof ApiError) {
    if (e.status === 401) return { kind: "login" };
    if (e.status === 503) {
      // 503 AUTH_SERVICE_UNAVAILABLE:ログインの確認先が止まっている(ログインしなおしても直らない)
      return {
        kind: "message",
        text: "いまログインの確認ができません。少し待ってから、もう一度お試しください。",
      };
    }
    if (e.status >= 500) return { kind: "unknown" };
    return { kind: "message", text: e.message };
  }
  return { kind: "unknown" }; // fetch そのものが失敗した(電波が切れた など)
}

// 修正のとき(/items/123)に、いまの備蓄を読みこむようす
type EditState =
  | { status: "loading" }
  | { status: "error"; problem: SaveProblem; notFound: boolean }
  | { status: "ready"; stock: Stock };

type OptionsState =
  | { status: "loading" }
  | { status: "error"; problem: SaveProblem }
  | { status: "ready"; options: StockOptions };

type FoodDraft = {
  manual?: Pick<FoodDraft, "form" | "tags" | "tagText">;
  form: StockForm;
  tags: string[];
  tagText: string;
  templateId: string | null;
  templateNotice: string | null;
  photo: PhotoState;
  beforePhoto: StockForm | null;
  front?: File;
  back?: File;
};

type PhotoState =
  | { status: "idle" | "manual" | "reading" }
  | { status: "unreadable" | "failed"; message: string }
  | { status: "candidate"; review: CandidateField[]; confirmed: boolean };

const PHOTO_FIELD_LABELS: Record<CandidateField, string> = {
  name: "商品名",
  category_major_code: "大分類",
  category_major_custom: "自由分類名",
  category_minor_code: "小分類",
  quantity_type: "管理方法",
  quantity: "数量",
  unit_code: "単位",
  expires_on: "期限",
  expiry_precision: "期限の精度",
  expiry_type: "期限の種類",
};

// UI-006 登録(手で入れる)と、備蓄の修正(/items/123。一覧の行を押して開く・モック v1.0 の「備蓄を修正」)
export default function NewStockPage() {
  const router = useRouter();
  const pathname = usePathname();
  const photoRoute = pathname === "/items/new/photo";
  // 修正(/items/123)も、登録と同じ白い画面・入力欄の見た目にする(12/12 最新モックの「食品を修正」)
  const registrationRoute =
    photoRoute || pathname === "/items/new" || /^\/items\/[0-9]+$/.test(pathname);
  // 修正のときは、URL の数字が備蓄の ID(app/items/[id]/page.tsx はこの画面をそのまま使う)
  const editId = /^\/items\/([0-9]+)$/.exec(pathname)?.[1] ?? null;
  const guide = useOnboarding(
    3,
    STOCK_API_MODE === "api" && (pathname === "/items/new" || pathname === "/items/new/photo"),
  );
  const progress = guide.progress;
  const [editState, setEditState] = useState<EditState>({ status: "loading" });
  const editing = editState.status === "ready" ? editState.stock : null;
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [form, setForm] = useState<StockForm>(EMPTY_FORM);
  const [errors, setErrors] = useState<FormErrors>({});
  // お試し(mock)モードは手元の選択肢をすぐ使う。
  // api モードは GET /v1/stock-options が取れるまで登録できない(取れないときに手元の選択肢へ
  // 切りかえると、DB にない分類コードを送ってしまうため。PR #65 ゆりさんの指摘①)
  const [optionsState, setOptionsState] = useState<OptionsState>(
    STOCK_API_MODE === "mock"
      ? { status: "ready", options: FALLBACK_OPTIONS }
      : { status: "loading" },
  );
  const [saving, setSaving] = useState(false);
  // 用途タグ(#134)。# なしの名前で持つ
  const [tags, setTags] = useState<string[]>([]);
  // 保存する前の確認(モック v1.0「この内容で保存しますか?」)で確認している中身。
  // 期限が切れているときは「期限が切れています」の確認にする(past: true)。
  // 確認したときの値をそのまま保存する(確認のあとで入力が変わっても、確認していない値は送らない。再レビュー③)
  const [pendingSave, setPendingSave] = useState<{ payload: StockCreate; past: boolean } | null>(
    null,
  );
  const [saveProblem, setSaveProblem] = useState<SaveProblem | null>(null);
  const [otherErrors, setOtherErrors] = useState<string[]>([]);
  // エラーを出したあと、いちばん上のまちがいの欄へ移るための合図(再レビュー⑥)
  const [focusTick, setFocusTick] = useState(0);

  // 「食品から選ぶ」(#133)で選んだひな形の ID。保存のとき input_method "template" と一緒に送る
  const [templateId, setTemplateId] = useState<string | null>(null);
  const [templateNotice, setTemplateNotice] = useState<string | null>(null);
  // ひな形を読みこんでいる間は、入力・保存をできないようにする(読みこみで入力を上書きしない・PR #153 ゆりさんの指摘)
  const [templateLoading, setTemplateLoading] = useState(false);

  const [photo, setPhoto] = useState<PhotoState>({ status: "idle" });
  const [frontFile, setFrontFile] = useState<File>();
  const [backFile, setBackFile] = useState<File>();
  const [tagText, setTagText] = useState("");
  const photoDraft = useRef<StockForm | null>(null);
  const reading = useRef(false);
  const submitting = useRef(false);
  const draftIdentity = guide.identity;
  const manualDraft = useRef<FoodDraft["manual"]>(undefined);
  const [restoredRoute, setRestoredRoute] = useState<string>();
  const draftRoute =
    typeof window === "undefined"
      ? pathname
      : pathname +
        (!photoRoute &&
        /^\d+$/.test(new URLSearchParams(window.location.search).get("template") ?? "")
          ? "?template=" + new URLSearchParams(window.location.search).get("template")
          : "");
  useEffect(() => {
    if (!draftIdentity) return;
    const draft = readFoodDraft<FoodDraft>(draftIdentity, draftRoute);
    setRestoredRoute(draftRoute);
    if (!draft) return;
    setForm(draft.form);
    setTags(draft.tags);
    setTagText(draft.tagText);
    setTemplateId(draft.templateId);
    setTemplateNotice(draft.templateNotice);
    setPhoto(draft.photo);
    setFrontFile(draft.front);
    setBackFile(draft.back);
    photoDraft.current = draft.beforePhoto;
    manualDraft.current = draft.manual;
  }, [draftIdentity, draftRoute]);

  const photoMode = photoRoute && STOCK_API_MODE === "api" && photo.status !== "manual";
  const fromPhoto = photoMode && photo.status === "candidate";
  const photoReading = photoMode && photo.status === "reading";
  const photoNeedsConfirmation = photoMode && (!fromPhoto || !photo.confirmed);

  const photoManual = photoRoute && photo.status === "manual";
  useEffect(() => {
    if (fromPhoto || photoReading || photoManual) {
      document.getElementById("photo-stage-title")?.focus();
    }
  }, [fromPhoto, photoReading, photoManual]);
  const needsNewRemainingLevel =
    !editing && form.quantity_type === "bulk" && form.remaining_level === "empty";

  const loadOptions = useCallback(() => {
    if (STOCK_API_MODE === "mock") return;
    setOptionsState({ status: "loading" });
    stockApi
      .getStockOptions()
      .then((options) => setOptionsState({ status: "ready", options }))
      .catch((e: unknown) => {
        const problem = problemOf(e);
        setOptionsState({
          status: "error",
          problem:
            problem.kind === "unknown"
              ? { kind: "message", text: "分類などの選択肢を読みこめませんでした。" }
              : problem,
        });
      });
  }, []);

  useEffect(() => {
    loadOptions();
  }, [loadOptions]);

  // 修正のときは、いまの備蓄を読みこんで入力欄に入れる
  const loadStock = useCallback(() => {
    if (editId === null) return;
    setEditState({ status: "loading" });
    stockApi
      .getStock(editId)
      .then((stock) => {
        setForm(stockToForm(stock));
        setTags(tagsOf(stock));
        setEditState({ status: "ready", stock });
      })
      .catch((e: unknown) => {
        setEditState({
          status: "error",
          problem: problemOf(e),
          notFound: e instanceof ApiError && e.status === 404,
        });
      });
  }, [editId]);

  useEffect(() => {
    loadStock();
  }, [loadStock]);

  const options = optionsState.status === "ready" ? optionsState.options : null;
  const optionsReady = options !== null;

  // /items/new?template=ID で来たら、そのひな形で名前・分類・単位を入れる(モック v1.0 の「食品から選ぶ」)。
  // useSearchParams は Suspense が必要になるので、URL は画面が出たあとで読む
  useEffect(() => {
    if (!optionsReady || photoRoute || editId !== null || guide.checking) return;
    if (draftIdentity && readFoodDraft<FoodDraft>(draftIdentity, draftRoute)?.templateId) return;
    const id = new URLSearchParams(window.location.search).get("template");
    if (!id) return;
    const request = new AbortController();
    setTemplateLoading(true);
    fetchStockTemplates(request.signal)
      .then((items) => {
        if (request.signal.aborted) return;
        const item = items.find((t) => t.template_id === id);
        if (!item) {
          setTemplateNotice("選んだ食品が見つかりませんでした。入力して登録してください。");
          return;
        }
        setForm(templateToForm(item));
        setTemplateId(item.template_id);
        setTemplateNotice(null);
      })
      .catch(() => {
        if (!request.signal.aborted) {
          setTemplateNotice("選んだ食品を読みこめませんでした。入力して登録してください。");
        }
      })
      .finally(() => {
        if (!request.signal.aborted) setTemplateLoading(false);
      });
    return () => {
      request.abort();
      setTemplateLoading(false);
    };
  }, [optionsReady, photoRoute, editId, guide.checking, draftIdentity, draftRoute]);

  // エラーが画面に出たあとで、いちばん上のまちがいの欄へ移る(出す前に探すと、まだ見つからない)
  useEffect(() => {
    if (focusTick === 0) return;
    const first = document.querySelector<HTMLElement>("[aria-invalid='true']");
    // 大袋の残量のように、まとまり(div)に印がついているときは、中の最初の選択肢へ移る
    const target = first?.matches("input, select, textarea, button")
      ? first
      : (first?.querySelector<HTMLElement>("input, select, textarea, button") ?? first);
    target?.focus();
  }, [focusTick]);

  // 保存中・保存前の確認中は、入力を変えられないようにする(再レビュー②③)
  const locked =
    saving ||
    deleting ||
    confirmDelete ||
    pendingSave !== null ||
    photo.status === "reading" ||
    templateLoading;

  function rememberFood(event?: { preventDefault(): void }) {
    if (locked || reading.current || submitting.current) {
      event?.preventDefault();
      return;
    }
    if (!draftIdentity) return;
    saveFoodDraft(draftIdentity, draftRoute, {
      manual: manualDraft.current,
      form,
      tags,
      tagText,
      templateId,
      templateNotice,
      photo,
      beforePhoto: photoDraft.current,
      front: frontFile,
      back: backFile,
    } satisfies FoodDraft);
  }

  useEffect(() => {
    if (restoredRoute === draftRoute) rememberFood();
  });

  function returnToPhoto() {
    if (locked) return;
    manualDraft.current = { form, tags, tagText };
    setPhoto({ status: "idle" });
    setErrors({});
    setSaveProblem(null);
    setOtherErrors([]);
  }

  async function readPhotos(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!photoMode || !options || locked || reading.current || submitting.current) return;
    const photos = new FormData(event.currentTarget);
    if (frontFile) photos.set("front_image", frontFile);
    if (backFile) photos.set("back_image", backFile);
    const front = photos.get("front_image");
    if (!(front instanceof File) || !front.name) return;
    const back = photos.get("back_image");
    if (back instanceof File && !back.name && !back.size) photos.delete("back_image");

    reading.current = true;
    if (photo.status !== "candidate" || photoDraft.current === null) photoDraft.current = form;
    setForm(photoDraft.current);
    setErrors({});
    setSaveProblem(null);
    setOtherErrors([]);
    setPhoto({ status: "reading" });
    try {
      const result = await scanStockPhotos(photos);
      if (result.status === "unreadable") {
        setPhoto({ status: "unreadable", message: result.message });
        return;
      }
      setForm(formWithPhotoCandidate(photoDraft.current, result.candidate, options));
      setPhoto({ status: "candidate", review: result.review_fields, confirmed: false });
    } catch (error) {
      setPhoto({ status: "failed", message: scanErrorMessage(error) });
    } finally {
      reading.current = false;
    }
  }

  function invalidateCandidate() {
    if (photo.status === "idle" || locked || reading.current || submitting.current) return;
    if (photo.status === "candidate" && photoDraft.current) setForm(photoDraft.current);
    setPhoto({ status: "idle" });
    setErrors({});
    setSaveProblem(null);
    setOtherErrors([]);
  }

  function discardCandidate() {
    if (locked || reading.current || submitting.current) return;
    if (photo.status === "candidate" && photoDraft.current) setForm(photoDraft.current);
    if (photo.status !== "candidate" && manualDraft.current) {
      setForm(manualDraft.current.form);
      setTags(manualDraft.current.tags);
      setTagText(manualDraft.current.tagText);
    }
    setPhoto({ status: "manual" });
    setErrors({});
    setSaveProblem(null);
    setOtherErrors([]);
  }

  function update<K extends keyof StockForm>(key: K, value: StockForm[K]) {
    if (locked || reading.current || submitting.current) return;
    if (fromPhoto && photo.confirmed) setPhoto({ ...photo, confirmed: false });
    setForm((prev) => {
      const next = { ...prev, [key]: value };
      // 大分類を変えたら、合わない小分類を外す
      if (key === "category_major_code") next.category_minor_code = "";
      return next;
    });
  }

  function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (
      !options ||
      locked ||
      reading.current ||
      submitting.current ||
      photoNeedsConfirmation ||
      needsNewRemainingLevel
    )
      return;
    // 修正のときは、在庫が0・「なくなった」なら期限を空にできる(lib/stock/edit.ts)
    const result = editing
      ? toStockEditRequest(form)
      : toStockCreateRequestFromForm(form, [], fromPhoto ? "photo" : undefined);
    setErrors(result.ok ? {} : mapStockFormErrors(result.errors));
    setSaveProblem(null);
    setOtherErrors([]);
    if (!result.ok) {
      setFocusTick((n) => n + 1);
      return;
    }
    // チェックが通ったこの時点の値で、送る中身を決める
    const payload =
      templateId !== null && !fromPhoto && !editing
        ? withTemplate(result.payload, templateId)
        : result.payload;
    // 保存する前に、いつも確認する(モック v1.0)。期限が切れているときは、そのことを先に伝える
    const past = payload.expires_on !== null && payload.expires_on < todayInTokyo();
    setPendingSave({ payload, past });
  }

  async function save(payload: StockCreate) {
    if (reading.current || submitting.current) return;
    submitting.current = true;
    setPendingSave(null);
    setSaving(true);
    try {
      // タグは確認のダイアログの間は変えられない(フォームが止まる)ので、ここで入れる
      if (editing) {
        await stockApi.updateStock(editing.id, toStockPatch(payload, editing, tags));
      } else {
        await stockApi.createStock(withTags(payload, tags));
      }
      if (progress && !editing) {
        clearDraft(draftIdentity, 3);
        guide.recordFood();
        setForm(EMPTY_FORM);
        setTags([]);
        setTagText("");
        setTemplateId(null);
        setTemplateNotice(null);
        setPhoto({ status: "idle" });
        setFrontFile(undefined);
        setBackFile(undefined);
        photoDraft.current = null;
        manualDraft.current = undefined;
        setErrors({});
        setSaveProblem(null);
        setOtherErrors([]);
        submitting.current = false;
        setSaving(false);
        router.push("/items/new/photo");
      } else {
        router.push("/items?saved=1");
      }
    } catch (e) {
      submitting.current = false;
      setSaving(false);
      if (e instanceof ApiError && e.code === "VALIDATION_ERROR" && e.details.length > 0) {
        // API の項目別エラーを、その入力欄の下に出す(PR #65 ゆりさんの指摘③)。
        // 画面に欄が出ていない項目(例:小分類のない分類のとき)や、知らない項目は、保存ボタンの上にまとめて出す
        const fromApi: FormErrors = {};
        const others: string[] = [];
        const minorShown = (options?.minor_categories ?? []).some(
          (m) => m.major_code === form.category_major_code,
        );
        for (const d of e.details) {
          const name = apiFieldName(d.field);
          const key = FIELD_FROM_API[name];
          if (key && !(key === "category_minor_code" && !minorShown)) {
            fromApi[key] = fromApi[key] ?? d.message;
          } else {
            others.push(`${FIELD_LABELS[name] ?? name}:${d.message}`);
          }
        }
        setErrors(fromApi);
        setOtherErrors(others);
        setSaveProblem({ kind: "message", text: e.message });
        setFocusTick((n) => n + 1);
      } else {
        setSaveProblem(problemOf(e));
      }
    }
  }

  // 修正のときの「この備蓄を削除」(モック v1.0。確認してから消す)
  async function remove() {
    if (!editing || submitting.current) return;
    submitting.current = true;
    setDeleting(true);
    setSaveProblem(null);
    try {
      await stockApi.deleteStock(editing.id);
      router.push("/items?deleted=1");
    } catch (e) {
      submitting.current = false;
      setDeleting(false);
      setConfirmDelete(false);
      // もう消えていた(404)ときは、一覧へもどる
      if (e instanceof ApiError && e.status === 404) {
        router.push("/items?deleted=1");
        return;
      }
      setSaveProblem(problemOf(e));
    }
  }

  const title = editId !== null ? "食品を修正" : "備蓄を登録";

  // 修正のときに、いまの備蓄が読みこめない
  if (editId !== null && editState.status !== "ready") {
    return (
      <>
        <Link href="/items" className="rs-back">
          <Icon name="back" size={16} />
          戻る
        </Link>
        <h1 className="rs-h1">{title}</h1>
        {editState.status === "loading" ? (
          <p className="rs-loading" role="status">
            読みこみ中…
          </p>
        ) : editState.problem.kind === "login" ? (
          <div className="rs-load-error" role="alert">
            <p>ログインの期限が切れました。もう一度ログインしてください。</p>
            <Link href="/login" className="rs-btn">
              ログイン画面へ
            </Link>
          </div>
        ) : editState.notFound ? (
          <div className="rs-load-error" role="alert">
            <p>このストックは見つかりませんでした。削除されたかもしれません。</p>
            <Link href="/items" className="rs-btn">
              ストック一覧へ
            </Link>
          </div>
        ) : (
          <div className="rs-load-error" role="alert">
            <p>
              {editState.problem.kind === "message"
                ? editState.problem.text
                : "ストックを読みこめませんでした。"}
            </p>
            <button type="button" className="rs-btn" onClick={loadStock}>
              もう一度読みこむ
            </button>
          </div>
        )}
      </>
    );
  }

  if (!options) {
    return (
      <>
        <Link href="/items" className="rs-back">
          <Icon name="back" size={16} />
          戻る
        </Link>
        <h1 className="rs-h1">{title}</h1>
        {optionsState.status === "error" ? (
          optionsState.problem.kind === "login" ? (
            <div className="rs-load-error" role="alert">
              <p>ログインの期限が切れました。もう一度ログインしてください。</p>
              <Link href="/login" className="rs-btn">
                ログイン画面へ
              </Link>
            </div>
          ) : (
            <div className="rs-load-error" role="alert">
              <p>
                {optionsState.problem.kind === "message"
                  ? optionsState.problem.text
                  : "分類などの選択肢を読みこめませんでした。"}
              </p>
              <p className="rs-hint">
                選択肢が読みこめるまで、{editing ? "保存" : "登録"}はできません。
              </p>
              <button type="button" className="rs-btn" onClick={loadOptions}>
                もう一度読みこむ
              </button>
            </div>
          )
        ) : (
          <p className="rs-loading" role="status">
            選択肢を読みこんでいます…
          </p>
        )}
      </>
    );
  }

  const minors = options.minor_categories.filter((m) => m.major_code === form.category_major_code);
  const reviewFields = new Set(fromPhoto ? photo.review.map((field) => FIELD_FROM_API[field]) : []);
  const fieldMessages = (key: keyof FormErrors) => (
    <>
      {reviewFields.has(key) && (
        <p className="rs-hint" id={`${key}-review`}>
          要確認：
          {fromPhoto &&
            photo.review
              .filter((field) => FIELD_FROM_API[field] === key)
              .map((field) => PHOTO_FIELD_LABELS[field])
              .join("・")}
        </p>
      )}
      {errors[key] && (
        <p className="rs-error" id={`${key}-error`}>
          {errors[key]}
        </p>
      )}
    </>
  );
  const invalid = (key: keyof FormErrors, sharedReview?: keyof FormErrors) => {
    const descriptions = [
      errors[key] && `${key}-error`,
      reviewFields.has(key) && `${key}-review`,
      sharedReview && reviewFields.has(sharedReview) && `${sharedReview}-review`,
    ].filter(Boolean);
    return {
      "aria-invalid": errors[key] ? ("true" as const) : undefined,
      "aria-describedby": descriptions.join(" ") || undefined,
    };
  };

  const SaveButton = photoRoute ? Button : "button";
  const content = (
    <>
      {progress && (
        <OnboardingProgress
          step={3}
          identity={draftIdentity}
          onLeave={rememberFood}
          progress={progress}
          onClose={locked ? undefined : guide.dismiss}
        />
      )}
      {!photoReading &&
        (progress && photoRoute && photoManual ? (
          <button
            type="button"
            className={`rs-back ${registrationStyles.back}`}
            disabled={locked}
            onClick={returnToPhoto}
          >
            <Icon name="back" size={16} />
            戻る
          </button>
        ) : (
          <Link
            href={
              progress
                ? photoMode && !fromPhoto
                  ? "/items/recommended"
                  : "/items/new/photo"
                : "/items"
            }
            className={photoRoute ? `rs-back ${registrationStyles.back}` : "rs-back"}
            onNavigate={rememberFood}
          >
            <Icon name="back" size={16} />
            戻る
          </Link>
        ))}
      <h1
        className="rs-h1"
        id={photoRoute ? "photo-stage-title" : undefined}
        tabIndex={photoRoute ? -1 : undefined}
      >
        {photoReading
          ? "写真を読み取り中"
          : fromPhoto
            ? "読み取り結果を確認"
            : progress
              ? "家にある食品を登録しよう"
              : photoMode
                ? "食品を登録"
                : photoManual
                  ? "ストックを登録"
                  : title}
      </h1>
      {fromPhoto && (
        <p className={registrationStyles.reviewNotice}>
          読み取り候補を入れました。
          <br />
          内容を確認・修正してください。
        </p>
      )}

      {/* 写真・食品から選ぶは、登録のときだけ(モック v1.0 の「備蓄を修正」にはない) */}
      {!editing && (!photoRoute || (progress && photoManual)) && (
        <div className="rs-chips" role="group" aria-label="ほかの入れ方">
          {STOCK_API_MODE === "api" && !photoRoute && (
            <Link href="/items/new/photo" className="rs-chip" onNavigate={rememberFood}>
              <Icon name="camera" size={17} />
              写真で登録
            </Link>
          )}
          <Link href="/items/templates" onNavigate={rememberFood} className="rs-chip">
            <Icon name="basket" size={17} />
            食品から選ぶ
          </Link>
        </div>
      )}
      {templateLoading && (
        <p className="rs-loading" role="status">
          選んだ食品を読みこんでいます…
        </p>
      )}
      {templateNotice && (
        <p className="rs-hint" role="status">
          {templateNotice}
        </p>
      )}

      {photoMode && (
        <>
          <details
            open={!fromPhoto}
            hidden={photoReading}
            className={registrationStyles.photoPanel}
          >
            <summary hidden={!fromPhoto}>写真を確認・差し替える</summary>
            <Card className={registrationStyles.photoForm}>
              <form
                id="photo-scan"
                onSubmit={readPhotos}
                onChange={invalidateCandidate}
                aria-busy={photo.status === "reading"}
              >
                <fieldset className="rs-lock" disabled={locked}>
                  <legend>
                    <Icon name="camera" size={18} /> 写真で登録
                  </legend>
                  <UsageNotice kind="photo" refreshKey={photo.status} />
                  <p className={registrationStyles.photoLead}>
                    同じ商品の写真を1〜2枚選んでください。
                    <br />
                    商品名や期限が読める向きの写真を選んでください。1枚20MBまで。
                  </p>
                  <div className={registrationStyles.photoGrid}>
                    <PhotoPicker
                      side="front"
                      disabled={locked}
                      file={frontFile}
                      onSelection={(file) => {
                        setFrontFile(file);
                        if (file) invalidateCandidate();
                      }}
                      onRemove={invalidateCandidate}
                    />
                    <PhotoPicker
                      side="back"
                      disabled={locked}
                      file={backFile}
                      onSelection={(file) => {
                        setBackFile(file);
                        if (file) invalidateCandidate();
                      }}
                      onRemove={invalidateCandidate}
                    />
                  </div>
                  <Button type="submit" disabled={locked || !frontFile}>
                    {fromPhoto ? "もう一度読み取る" : "写真を読み取る"}
                  </Button>
                </fieldset>
                {photo.status === "unreadable" && <p role="status">{photo.message}</p>}
                {photo.status === "failed" && (
                  <p className="rs-save-error" role="alert">
                    {photo.message}
                  </p>
                )}
              </form>
            </Card>
          </details>

          <div className={registrationStyles.loadingPanel} data-reading={photoReading}>
            {photoReading && <Icon name="camera" size={46} />}
            <LoadingStatus
              variant="prominent"
              message={photoReading ? "商品名と期限を確認しています" : undefined}
            />
            {photoReading && <p>時間がかかる場合があります。</p>}
          </div>

          {(!fromPhoto || progress) && !photoReading && (
            <section className={registrationStyles.methods} aria-labelledby="registration-methods">
              <h2 id="registration-methods" className={registrationStyles.classificationHeading}>
                <Icon name="plus" size={18} /> ほかの登録方法
              </h2>
              <Card>
                <Link
                  href="/items/templates"
                  onNavigate={rememberFood}
                  className={registrationStyles.method}
                >
                  <span className={registrationStyles.methodIcon}>
                    <Icon name="package" size={25} />
                  </span>
                  <span>
                    <strong>食品から選ぶ</strong>
                    <small>よく備える食品から選んで登録</small>
                  </span>
                  <Icon name="chevronRight" />
                </Link>
              </Card>
              {!fromPhoto && (
                <Button
                  variant="secondary"
                  className={registrationStyles.method}
                  disabled={locked}
                  aria-label="手入力する"
                  onClick={discardCandidate}
                >
                  <span className={registrationStyles.methodIcon}>
                    <Icon name="pencil" size={25} />
                  </span>
                  <span>
                    <strong>手入力する</strong>
                    <small>リストにない食品も登録できる</small>
                  </span>
                  <Icon name="chevronRight" />
                </Button>
              )}
            </section>
          )}
        </>
      )}

      <form
        className="rs-form"
        onSubmit={onSubmit}
        noValidate
        aria-busy={saving}
        hidden={photoMode && !fromPhoto}
        id={fromPhoto ? "photo-review-form" : undefined}
      >
        <fieldset className="rs-lock" disabled={locked}>
          <div className="rs-field">
            <label htmlFor="name">
              商品名<em>必須</em>
            </label>
            <input
              id="name"
              className={photoRoute ? sharedStyles.input : undefined}
              value={form.name}
              placeholder="例:シーチキン Lフレーク"
              onChange={(e) => update("name", e.target.value)}
              {...invalid("name")}
            />
            {fieldMessages("name")}
          </div>

          {fromPhoto && (
            <h2 className={registrationStyles.classificationHeading}>
              <Icon name="package" size={18} /> 食材の分類
            </h2>
          )}
          <div className="rs-field">
            <label htmlFor="major">
              {fromPhoto ? (
                "大分類"
              ) : (
                <>
                  <span className={registrationStyles.fieldGlyph}>
                    <Icon name="package" size={16} />
                  </span>
                  食材の分類
                </>
              )}
              <em>必須</em>
            </label>
            <select
              id="major"
              value={form.category_major_code}
              onChange={(e) => update("category_major_code", e.target.value)}
              {...invalid("category_major_code")}
            >
              <option value="">選んでください</option>
              {options.major_categories.map((o) => (
                <option key={o.code} value={o.code}>
                  {o.label}
                </option>
              ))}
            </select>
            {fieldMessages("category_major_code")}
            {form.category_major_code === "other" && (
              <>
                <input
                  aria-label="分類名(自由入力)"
                  className="rs-sub-input"
                  value={form.category_major_custom}
                  placeholder="分類名を入れてください(20文字まで)"
                  onChange={(e) => update("category_major_custom", e.target.value)}
                  {...invalid("category_major_custom")}
                />
                {fieldMessages("category_major_custom")}
              </>
            )}
          </div>

          {minors.length > 0 && (
            <div className="rs-field">
              <label htmlFor="minor">小分類</label>
              <select
                id="minor"
                value={form.category_minor_code}
                onChange={(e) => update("category_minor_code", e.target.value)}
                {...invalid("category_minor_code")}
              >
                <option value="">わからない・あとで</option>
                {minors.map((o) => (
                  <option key={o.code} value={o.code}>
                    {o.label}
                  </option>
                ))}
              </select>
              {fieldMessages("category_minor_code")}
              <p className="rs-hint">小分類が入っていると、食事の提案に使えます。</p>
            </div>
          )}

          <fieldset className="rs-field">
            <legend className={registrationStyles.managementLegend}>
              管理のしかた<em>必須</em>
            </legend>
            <div className="rs-segment">
              {(
                [
                  ["count", "数で管理"],
                  ["bulk", "大袋"],
                ] as const
              ).map(([value, label]) => (
                <label key={value} className={form.quantity_type === value ? "on" : ""}>
                  <input
                    {...invalid("quantity_type")}
                    type="radio"
                    name="quantity_type"
                    value={value}
                    checked={form.quantity_type === value}
                    onChange={() => update("quantity_type", value)}
                  />
                  {label}
                </label>
              ))}
            </div>
            {fieldMessages("quantity_type")}
          </fieldset>

          {form.quantity_type === "count" ? (
            <div className="rs-field">
              <label htmlFor="quantity">
                個数<em>必須</em>
              </label>
              <div className="rs-qty">
                <button
                  type="button"
                  aria-label="1へらす"
                  onClick={() =>
                    update(
                      "quantity",
                      String(Math.max(0, Math.trunc(Number(form.quantity) || 0) - 1)),
                    )
                  }
                >
                  −
                </button>
                <input
                  id="quantity"
                  inputMode="numeric"
                  value={form.quantity}
                  onChange={(e) => update("quantity", e.target.value)}
                  {...invalid("quantity")}
                />
                <button
                  type="button"
                  aria-label="1ふやす"
                  onClick={() =>
                    update(
                      "quantity",
                      String(Math.min(999, Math.trunc(Number(form.quantity) || 0) + 1)),
                    )
                  }
                >
                  ＋
                </button>
                <select
                  aria-label="単位"
                  value={form.unit_code}
                  onChange={(e) => update("unit_code", e.target.value)}
                  {...invalid("unit_code")}
                >
                  <option value="">単位</option>
                  {options.units.map((o) => (
                    <option key={o.code} value={o.code}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </div>
              {fieldMessages("quantity")}
              {fieldMessages("unit_code")}
            </div>
          ) : (
            <fieldset className="rs-field">
              <legend>
                残量<em>必須</em>
              </legend>
              <div className="rs-segment">
                {(editing ? [...REMAINING_ON_CREATE, "empty" as const] : REMAINING_ON_CREATE).map(
                  (level) => (
                    <label key={level} className={form.remaining_level === level ? "on" : ""}>
                      <input
                        type="radio"
                        {...invalid("remaining_level", "quantity")}
                        name="remaining_level"
                        value={level}
                        checked={form.remaining_level === level}
                        onChange={() => update("remaining_level", level)}
                      />
                      {REMAINING_LABELS[level]}
                    </label>
                  ),
                )}
              </div>
              {needsNewRemainingLevel && (
                <p className="rs-hint">新規登録では、残量を選び直してください。</p>
              )}
              {fieldMessages("remaining_level")}
              {fieldMessages("quantity")}
            </fieldset>
          )}

          <div className="rs-field">
            <label htmlFor="expiry">期限{!fromPhoto && !editing && <em>必須</em>}</label>
            <div className="rs-expiry-row">
              {form.month_only ? (
                <input
                  id="expiry"
                  type="month"
                  value={form.expires_month}
                  onChange={(e) => update("expires_month", e.target.value)}
                  {...invalid("expiry")}
                />
              ) : (
                <input
                  id="expiry"
                  type="date"
                  value={form.expires_on}
                  onChange={(e) => update("expires_on", e.target.value)}
                  {...invalid("expiry")}
                />
              )}
              <select
                aria-label="期限の種類"
                value={form.expiry_type}
                onChange={(e) => update("expiry_type", e.target.value as StockForm["expiry_type"])}
                {...invalid("expiry_type")}
              >
                <option value="best_before">賞味期限</option>
                <option value="use_by">消費期限</option>
                <option value="estimated">推奨される食べきり目安</option>
                <option value="">わからない</option>
              </select>
            </div>
            {/* 期限の下の案内(モック v1.0)。お米・食べきり目安のときは、精米からの目安を出す */}
            {form.category_minor_code === "rice" || form.expiry_type === "estimated" ? (
              <p className="rs-hint">
                お米は精米から約1か月を参考に、目安の日を確認・入力してください。実際の賞味期限とは区別します。
              </p>
            ) : (
              <p className="rs-hint">製造日ではなく、賞味期限・消費期限か確かめてください。</p>
            )}
            <label className="rs-check">
              <input
                type="checkbox"
                aria-describedby={reviewFields.has("expiry") ? "expiry-review" : undefined}
                checked={form.month_only}
                onChange={(e) => update("month_only", e.target.checked)}
              />
              年月のみで入力
            </label>
            {fromPhoto && <p className="rs-hint">個数が0の場合は、期限を空欄にできます。</p>}
            {editing && (
              <p className="rs-hint">
                数が0または「なくなった」の場合は、期限を空欄で保存できます。期限を消すときは日付欄を空にしてください。
              </p>
            )}
            {form.month_only && <p className="rs-hint">その月の最後の日として保存します。</p>}
            {fieldMessages("expiry")}
            {fieldMessages("expiry_type")}
          </div>

          <div className="rs-field">
            <label htmlFor="storage">
              <span className={registrationStyles.fieldGlyph}>
                <Icon name="storage" size={16} />
              </span>
              保管場所
            </label>
            <select
              id="storage"
              value={form.storage_location_code}
              onChange={(e) => update("storage_location_code", e.target.value)}
              {...invalid("storage_location_code")}
            >
              <option value="">入れない(未登録)</option>
              {options.storage_locations.map((o) => (
                <option key={o.code} value={o.code}>
                  {o.label}
                </option>
              ))}
            </select>
            {fieldMessages("storage_location_code")}
          </div>

          <div className="rs-field">
            <label htmlFor="content_amount">内容量(1つあたり)</label>
            <div className="rs-content">
              <input
                id="content_amount"
                inputMode="decimal"
                value={form.content_amount}
                placeholder="例:70"
                onChange={(e) => update("content_amount", e.target.value)}
                {...invalid("content_amount")}
              />
              <select
                aria-label="内容量の単位"
                value={form.content_unit}
                onChange={(e) =>
                  update("content_unit", e.target.value as StockForm["content_unit"])
                }
                {...invalid("content_amount")}
              >
                <option value="">―</option>
                <option value="g">g</option>
                <option value="ml">mL</option>
              </select>
            </div>
            {fieldMessages("content_amount")}
          </div>

          <TagField value={tags} onChange={setTags} draftText={tagText} onDraftText={setTagText} />
        </fieldset>

        {saveProblem && (
          <div className="rs-error rs-save-error" role="alert">
            {saveProblem.kind === "message" && <p>{saveProblem.text}</p>}
            {saveProblem.kind === "login" && (
              <p>
                ログインの期限が切れました。入れた内容はまだ保存されていません。
                <Link href="/login">ログインしなおす</Link>
              </p>
            )}
            {saveProblem.kind === "unknown" &&
              (editing ? (
                <p>
                  通信がうまくいかず、保存できたか確かめられませんでした。
                  <Link href="/items">ストック一覧</Link>
                  で確かめてから、もう一度開いてください。
                </p>
              ) : (
                <p>
                  通信がうまくいかず、保存できたか確かめられませんでした。もう一度保存する前に、
                  <Link href="/items">ストック一覧</Link>
                  で登録されていないか確かめてください(二重に登録しないため)。
                </p>
              ))}
            {otherErrors.length > 0 && (
              <ul>
                {otherErrors.map((m) => (
                  <li key={m}>{m}</li>
                ))}
              </ul>
            )}
          </div>
        )}

        {fromPhoto && (
          <div className="rs-field">
            <p id="photo-review-help" className="rs-hint">
              読み取り結果には間違いが含まれることがあります。「要確認」はAIが判断に迷った項目です。
              「要確認」以外も含め、すべての項目を写真や商品の表示と照らし合わせて確認・修正してください。
              商品名、分類、数量と単位（大袋は残量）、内容量、期限の日付・年月と種類を確かめてください。
            </p>
            {photo.review.length > 0 && (
              <p className="rs-hint">
                要確認：{photo.review.map((field) => PHOTO_FIELD_LABELS[field]).join("・")}
              </p>
            )}
            <button
              type="button"
              className="rs-btn rs-btn-sub"
              aria-describedby="photo-review-help"
              disabled={locked || photo.confirmed}
              onClick={() => setPhoto({ ...photo, confirmed: true })}
            >
              {photo.confirmed ? "すべての項目を確認済み" : "すべての項目を確認した"}
            </button>
          </div>
        )}
        {fromPhoto && (
          <div className={registrationStyles.reviewDecision}>
            <Button variant="secondary" disabled={locked} onClick={discardCandidate}>
              候補を破棄して手入力
            </Button>
          </div>
        )}
        <div className="rs-actions">
          <Link
            href={progress ? "/items/new/photo" : "/items"}
            className="rs-btn rs-btn-sub"
            onNavigate={rememberFood}
          >
            やめる
          </Link>
          <SaveButton
            type="submit"
            className={photoRoute ? undefined : "rs-btn"}
            disabled={locked || photoNeedsConfirmation || needsNewRemainingLevel}
          >
            {saving ? "保存中…" : "保存する"}
          </SaveButton>
        </div>
        {editing && (
          <button
            type="button"
            className="rs-btn rs-btn-danger"
            disabled={locked}
            onClick={() => setConfirmDelete(true)}
          >
            このストックを削除
          </button>
        )}
      </form>

      {progress && !fromPhoto && !photoReading && (
        <div className="rs-action-stack">
          <p role="status">
            {progress.registered
              ? "食品を登録しました。続けて登録できます。"
              : "このステップではまだ食品を登録していません。"}
          </p>
          <Button
            variant={progress.registered ? "primary" : "secondary"}
            disabled={locked}
            onClick={progress.registered ? guide.next : guide.finishWithoutFood}
          >
            {progress.registered ? "レシピへ進む" : "あとで登録する"}
          </Button>
        </div>
      )}
      {pendingSave && (
        <div className="rs-dialog-back">
          <div
            className="rs-dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="save-title"
            aria-describedby="save-body"
          >
            {pendingSave.past ? (
              <>
                <p id="save-title">期限が切れています</p>
                <p id="save-body" className="rs-dialog-sub">
                  この内容で{editing ? "保存" : "登録"}しますか?
                </p>
              </>
            ) : (
              <>
                <p id="save-title">この内容で保存しますか?</p>
                <p id="save-body" className="rs-dialog-sub">
                  {pendingSave.payload.name}をストック一覧に反映します。
                </p>
              </>
            )}
            <div className="rs-actions">
              <button
                type="button"
                className="rs-btn rs-btn-sub"
                onClick={() => setPendingSave(null)}
              >
                戻る
              </button>
              <button
                type="button"
                className="rs-btn"
                onClick={() => void save(pendingSave.payload)}
              >
                {pendingSave.past && !editing ? "登録する" : "保存する"}
              </button>
            </div>
          </div>
        </div>
      )}

      {confirmDelete && editing && (
        <div className="rs-dialog-back">
          <div
            className="rs-dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-title"
            aria-describedby="delete-body"
          >
            <p id="delete-title">このストックを削除しますか?</p>
            <p id="delete-body" className="rs-dialog-sub">
              {editing.name}をストック一覧から削除します。
            </p>
            <div className="rs-actions">
              <button
                type="button"
                className="rs-btn rs-btn-sub"
                disabled={deleting}
                onClick={() => setConfirmDelete(false)}
              >
                戻る
              </button>
              <button
                type="button"
                className="rs-btn rs-btn-danger"
                disabled={deleting}
                onClick={() => void remove()}
              >
                {deleting ? "削除中…" : "削除する"}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
  return registrationRoute ? (
    <div className={`${sharedStyles.scope} ${registrationStyles.registration}`}>{content}</div>
  ) : (
    content
  );
}
