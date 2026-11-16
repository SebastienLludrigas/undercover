import { useState } from "react";
import { saveTheme, savedTheme, type Theme } from "./theme";

const CHOICES: [Theme, string][] = [
  ["light", "Light"],
  ["dark", "Dark"],
  ["system", "Same as the computer"],
];

/** The three-way choice of appearance, which this browser remembers. */
export function Appearance() {
  const [theme, setTheme] = useState(savedTheme);
  return (
    <fieldset className="segmented">
      <legend className="sr-only">Appearance</legend>
      {CHOICES.map(([value, label]) => (
        <label key={value}>
          <input
            type="radio"
            name="appearance"
            value={value}
            checked={theme === value}
            onChange={() => {
              saveTheme(value);
              setTheme(value);
            }}
          />
          {label}
        </label>
      ))}
    </fieldset>
  );
}
