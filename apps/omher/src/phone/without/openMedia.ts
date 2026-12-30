// In place of opening a file with the computer's own app.
import { say } from "../PhoneNotice";

export const canOpenFiles = () => false;
export const openMedia = async (_path: string, _reveal = false): Promise<void> => say("phone.fileOnComputer");
export const revealLabel = () => "";
