import { useId } from 'react';
import { AUTOMATIC_MODE_EXPLANATION, RULE_ACTIONS } from './constants';

/** Recommend / automatic choice; automatic is only enabled for the catalogue's low-risk actions. */
export function RuleModeField({
  action,
  mode,
  onChange,
  disabled = false,
  automaticAllowed: allowed,
}: {
  action: string;
  mode: 'recommend' | 'automatic';
  onChange: (mode: 'recommend' | 'automatic') => void;
  disabled?: boolean;
  /** From the API catalogue (useRuleCatalogue); defaults to the bundled catalogue. */
  automaticAllowed?: boolean;
}) {
  const id = useId();
  const automaticAllowed = allowed ?? !!RULE_ACTIONS[action]?.automatic;
  return (
    <fieldset className="field" aria-describedby={`${id}-hint`}>
      <legend className="font-semibold">Mode</legend>
      <label className="flex items-center gap-2">
        <input
          type="radio"
          name={`${id}-mode`}
          value="recommend"
          checked={mode === 'recommend'}
          onChange={() => onChange('recommend')}
          disabled={disabled}
        />
        Recommend — create a recommendation for a person to apply
      </label>
      <label className="flex items-center gap-2">
        <input
          type="radio"
          name={`${id}-mode`}
          value="automatic"
          checked={mode === 'automatic'}
          onChange={() => onChange('automatic')}
          disabled={disabled || !automaticAllowed}
        />
        Automatic — act immediately
      </label>
      <small id={`${id}-hint`} className="text-muted">
        {AUTOMATIC_MODE_EXPLANATION}
        {!automaticAllowed && action ? ' The selected action can only recommend.' : ''}
      </small>
    </fieldset>
  );
}
