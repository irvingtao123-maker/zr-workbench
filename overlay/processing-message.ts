/** Translate service errors stored by earlier versions without touching quoted material. */
export function processingMessage(message: string): string {
  return message.replace(/OpenAI|模型服务/g, "外部提取服务")
    .replace(/指定模型|模型/g, "提取服务");
}
