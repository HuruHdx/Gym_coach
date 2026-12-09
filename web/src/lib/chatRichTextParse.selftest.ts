/**
 * 有序列表规则自检（无 vitest：用 tsx 跑）。
 *   npx --yes tsx src/lib/chatRichTextParse.selftest.ts
 */
import { matchOrderedListItem } from "./chatRichTextParse";

function assert(cond: unknown, msg: string): void {
  if (!cond) throw new Error(msg);
}

assert(matchOrderedListItem("1、先热身") === "先热身", "中文顿号无空格");
assert(matchOrderedListItem("1、 先热身") === "先热身", "中文顿号有空格");
assert(matchOrderedListItem("1. 热身") === "热身", "点号+空格");
assert(matchOrderedListItem("12. 收尾拉伸") === "收尾拉伸", "多位数编号");
assert(matchOrderedListItem("1.5kg") === null, "不误伤小数重量");
assert(matchOrderedListItem("做 1.5kg 飞鸟") === null, "句中小数不当列表");
assert(matchOrderedListItem("- 不是有序") === null, "无序列表不走 OL");

console.log("chatRichTextParse.selftest: ok");
