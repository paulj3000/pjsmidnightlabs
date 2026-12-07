import { MarkdownDoc } from './MarkdownDoc';
import { QA_DOC_LINKS, type QaDoc } from './qaDocs';

/** Lazy-loadable page for one QA document (the Markdown is fetched with the page chunk). */
export async function loadQaDocPage(doc: QaDoc) {
  const { default: source } = await doc.load();
  return {
    default: function QaDocPage() {
      return (
        <MarkdownDoc source={source} title={doc.title} description={doc.description} linkMap={QA_DOC_LINKS} />
      );
    },
  };
}
