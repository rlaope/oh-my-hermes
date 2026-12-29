export type Row = Record<string, unknown>;
export const now = () => Math.floor(Date.now() / 1000);

/** Each list uses its own title, author and age. Read the clock for each timestamp as the list is built. */
export function taskRow({ title, author, age }: { title: string; author: string; age: number }) {
  return (repo: string, number: number, p: Row = {}): Row => ({
    repo,
    number,
    title: `${title} ${repo}#${number}`,
    url: `https://github.com/${repo}/pull/${number}`,
    pr: true,
    draft: false,
    state: "open",
    author,
    labels: [],
    created: now() - age,
    updated: now() - number * 60,
    asked: false,
    ci: "",
    review: "",
    conflict: false,
    requested: 0,
    ...p,
  });
}
