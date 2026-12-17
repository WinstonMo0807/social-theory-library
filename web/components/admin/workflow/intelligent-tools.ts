import {createContext} from "react";

export const EditorTools=createContext<((web?:boolean)=>void)|null>(null);
