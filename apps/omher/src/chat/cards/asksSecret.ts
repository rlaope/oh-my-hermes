import words from "./secretWords.json";

/** Words that ask for something no chat message should carry: the question gets a line that says where it belongs. The
 *  bridge has the same list (SECRET_WORDS, rule 123) and keeps no answer to such a question; a test keeps them equal. */
const SECRET = new RegExp(words.any_case.join("|"), "i");
/** Only in capitals: "PIN" ("pin this" is about something else) and names like GITHUB_TOKEN. */
const NAMES = new RegExp(words.exact_case.join("|"));
export const asksSecret = (question: string) => SECRET.test(question) || NAMES.test(question);
