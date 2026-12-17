type JsonLdObject = Record<string, unknown>;

interface JsonLdProps {
  data: JsonLdObject | JsonLdObject[];
}

/**
 * Server Component：直接於 SSR HTML 輸出 <script type="application/ld+json">
 * 會跳脫 `<` 字元，避免內容中的 `</script>` 造成 HTML 注入。
 */
export function JsonLd({ data }: JsonLdProps) {
  const json = JSON.stringify(data).replace(/</g, "\\u003c");
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{ __html: json }}
    />
  );
}
