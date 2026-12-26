// The phone page's slots (in place of features.ts, which takes every *.slot.tsx, the side panel and Settings with it).
import Activity from "../../chat/activity/Activity.slot";
import Cards from "../../chat/cards/Cards.slot";
import ModelPicker from "../../chat/model/ModelPicker.slot";
import RoutineLine from "../../routines/RoutineLine.slot";
import type { Slots } from "../../features";

export const slots: Slots = { activity: Activity, cards: Cards, modelPicker: ModelPicker, routineLine: RoutineLine };
