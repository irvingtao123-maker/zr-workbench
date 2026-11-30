import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "中融项目工作台",
  description: "项目资料、资产台账与债权事务",
  robots: { index: false, follow: false },
};

export default function Layout({children}: {children: ReactNode}) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
