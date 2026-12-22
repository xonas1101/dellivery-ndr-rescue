import type { ComponentPropsWithRef } from "react";

type Variant = "primary" | "secondary" | "quiet" | "danger" | "ops";

// React 19: `ref` is a plain prop on function components, so it passes through `rest`.
export interface ButtonProps extends ComponentPropsWithRef<"button"> {
  variant?: Variant;
  size?: "sm" | "md";
}

export function Button({ variant = "secondary", size = "md", className, type = "button", ...rest }: ButtonProps) {
  return <button type={type} className={`btn btn--${variant} btn--${size} ${className ?? ""}`} {...rest} />;
}
