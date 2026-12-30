// The source of every documentation page next to the page itself (/docs/quick-start.md), for assistants.
import { site } from '../../config';
import { loadDocs, type DocPage } from '../../lib/docs';

export function getStaticPaths() {
  const { order, pages } = loadDocs();
  return order.map((slug) => ({ params: { slug }, props: { page: pages.get(slug)! } }));
}

export const GET = ({ props }: { props: { page: DocPage } }) => {
  const { page } = props;
  return new Response(`# ${page.title}\n\nSource: ${site}${page.url}\n\n${page.description}\n\n${page.markdown.trim()}\n`, {
    headers: { 'content-type': 'text/markdown; charset=utf-8' },
  });
};
