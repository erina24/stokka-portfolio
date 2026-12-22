import { notFound } from "next/navigation";
import { AppFrame, AppHeader, BottomNav } from "@/components/shared-ui/navigation";
import type { NavSection } from "@/components/shared-ui/navigation";
import ui from "@/components/shared-ui/shared-ui.module.css";
import { SharedUiPreview } from "./SharedUiPreview";

const destinations = {
  stock: "/dev/shared-ui?tab=stock",
  register: "/dev/shared-ui?tab=register",
  recipes: "/dev/shared-ui?tab=recipes",
  disaster: "/dev/shared-ui?tab=disaster",
};

export default async function Page({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string | string[] }>;
}) {
  if (process.env.NODE_ENV !== "development") notFound();
  const { tab } = await searchParams;
  const current =
    typeof tab === "string" && Object.hasOwn(destinations, tab)
      ? (tab as NavSection)
      : tab === "settings"
        ? undefined
        : "stock";

  return (
    <div className={ui.scope}>
      <AppFrame
        header={
          <AppHeader
            homeHref="/dev/shared-ui"
            settingsHref="/dev/shared-ui?tab=settings"
            settingsCurrent={tab === "settings"}
          />
        }
        navigation={<BottomNav current={current} destinations={destinations} />}
      >
        <SharedUiPreview />
      </AppFrame>
    </div>
  );
}
