import { PanelLeft, Plus } from "lucide-react";
import { createContext, useContext } from "react";
import { IconButton } from "../ui";
import { HugoFace } from "./HugoFace";

/** Lets views open the sidebar drawer and start a chat on small screens. */
export const ShellContext = createContext<{ openSidebar: () => void; newChat: () => void }>({ openSidebar: () => undefined, newChat: () => undefined });

export function MobileMenuButton() {
  const { openSidebar } = useContext(ShellContext);
  return (
    <IconButton label="Open sidebar" className="-ml-2 md:hidden" onClick={openSidebar}>
      <PanelLeft size={16} />
    </IconButton>
  );
}

/** The bar above a chat on a phone: menu, mark, new chat. */
export function MobileTopBar() {
  const { openSidebar, newChat } = useContext(ShellContext);
  return (
    <div className="flex shrink-0 items-center justify-between px-3 py-2 md:hidden">
      <IconButton label="Open sidebar" size="lg" onClick={openSidebar}>
        <PanelLeft size={17} />
      </IconButton>
      <HugoFace size={26} />
      <IconButton label="Start a new chat" size="lg" onClick={newChat}>
        <Plus size={17} />
      </IconButton>
    </div>
  );
}
