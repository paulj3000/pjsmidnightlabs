import { MarkdownDoc } from './MarkdownDoc';
import type { MarkdownHelpDoc } from './workDocs';

/** Lazy-loadable page for one Task Manager or Integrations document (the Markdown is fetched with the page chunk). */
export async function loadWorkDocPage(doc: MarkdownHelpDoc, linkMap: Record<string, string>) {
  const { default: source } = await doc.load();
  return {
    default: function WorkDocPage() {
      return (
        <MarkdownDoc source={source} title={doc.title} description={doc.description} linkMap={linkMap} />
      );
    },
  };
}
