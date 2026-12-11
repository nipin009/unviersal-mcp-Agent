import { Menu as MenuIcon } from "lucide-react";
import { createContext, useContext } from "react";
import { IconButton } from "../ui";

/** Lets views open the sidebar drawer on small screens. */
export const ShellContext = createContext<{ openSidebar: () => void }>({ openSidebar: () => undefined });

export function MobileMenuButton() {
  const { openSidebar } = useContext(ShellContext);
  return (
    <IconButton label="Open sidebar" className="-ml-2 md:hidden" onClick={openSidebar}>
      <MenuIcon size={18} />
    </IconButton>
  );
}
