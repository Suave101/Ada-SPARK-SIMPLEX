package body Simplex_Controller with SPARK_Mode is

   function Baseline_Control (Current : Safe_State) return Command_Type is
   begin
      if Current > 10 then
         return -10;
      elsif Current < -10 then
         return 10;
      else
         return -Current;
      end if;
   end Baseline_Control;

   procedure Step
     (Current     : in  Safe_State;
      Complex_Cmd : in  Command_Type;
      Output_Cmd  : out Command_Type;
      Active_Mode : out Controller_Mode)
   is
      Predicted_Next : constant Integer := Current + Complex_Cmd;
   begin
      if Predicted_Next in Safe_State then
         Output_Cmd  := Complex_Cmd;
         Active_Mode := Complex;
      else
         Output_Cmd  := Baseline_Control (Current);
         Active_Mode := Baseline;
      end if;
   end Step;

end Simplex_Controller;